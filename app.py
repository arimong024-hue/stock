# -*- coding: utf-8 -*-
"""
국내 주식 매수/매도 신호 웹앱 (모바일 접속용)
================================================
Streamlit으로 만든 개인용 웹앱입니다.
스마트폰 브라우저로 접속해서 종목의 매수/매도 신호를 확인할 수 있습니다.

※ 이 신호는 참고용 기술적 지표이며 투자 조언이 아닙니다.
"""

import os
import certifi

# 윈도우 인증서 저장소 문제를 우회하기 위해 certifi의 신뢰 인증서를 강제로 사용
os.environ["SSL_CERT_FILE"] = certifi.where()
os.environ["REQUESTS_CA_BUNDLE"] = certifi.where()

import streamlit as st
import FinanceDataReader as fdr
import pandas as pd
from datetime import datetime, timedelta
import ssl

# 일부 PC에서는 백신/보안 프로그램의 HTTPS 검사 기능 때문에
# 인증서 신뢰 오류(SSL: CERTIFICATE_VERIFY_FAILED 등)가 발생할 수 있습니다.
# 이 앱은 민감한 개인정보가 아닌 공개 주가 데이터만 가져오므로,
# 아래 설정으로 인증서 검증을 건너뛰어 오류를 방지합니다.
try:
    ssl._create_default_https_context = ssl._create_unverified_context
except AttributeError:
    pass


# ----------------------------------------------------------------
# 0. 비밀번호 보호 (나만 접속 가능하게)
# ----------------------------------------------------------------
def check_password():
    """비밀번호가 맞을 때까지 화면을 막습니다."""

    def password_entered():
        if st.session_state["password"] == st.secrets["APP_PASSWORD"]:
            st.session_state["password_correct"] = True
            del st.session_state["password"]
        else:
            st.session_state["password_correct"] = False

    if "password_correct" not in st.session_state:
        st.text_input("비밀번호", type="password", on_change=password_entered, key="password")
        return False
    elif not st.session_state["password_correct"]:
        st.text_input("비밀번호", type="password", on_change=password_entered, key="password")
        st.error("비밀번호가 틀렸습니다.")
        return False
    else:
        return True


# ----------------------------------------------------------------
# 1. 지표 계산 함수 (이전 버전과 동일)
# ----------------------------------------------------------------
def add_moving_averages(df, short=5, long=20):
    df["MA_short"] = df["Close"].rolling(window=short).mean()
    df["MA_long"] = df["Close"].rolling(window=long).mean()
    return df


def add_rsi(df, period=14):
    delta = df["Close"].diff()
    gain = delta.where(delta > 0, 0.0)
    loss = -delta.where(delta < 0, 0.0)
    avg_gain = gain.rolling(window=period).mean()
    avg_loss = loss.rolling(window=period).mean()
    rs = avg_gain / avg_loss
    df["RSI"] = 100 - (100 / (1 + rs))
    return df


def add_macd(df, fast=12, slow=26, signal=9):
    ema_fast = df["Close"].ewm(span=fast, adjust=False).mean()
    ema_slow = df["Close"].ewm(span=slow, adjust=False).mean()
    df["MACD"] = ema_fast - ema_slow
    df["MACD_signal"] = df["MACD"].ewm(span=signal, adjust=False).mean()
    return df


def judge_signal(df):
    if len(df) < 30:
        return None

    today = df.iloc[-1]
    yesterday = df.iloc[-2]
    score = 0
    reasons = []

    if yesterday["MA_short"] < yesterday["MA_long"] and today["MA_short"] >= today["MA_long"]:
        score += 2
        reasons.append("골든크로스 발생 (단기 이평선이 장기 이평선을 상향 돌파)")
    elif yesterday["MA_short"] > yesterday["MA_long"] and today["MA_short"] <= today["MA_long"]:
        score -= 2
        reasons.append("데드크로스 발생 (단기 이평선이 장기 이평선을 하향 돌파)")

    if today["RSI"] < 30:
        score += 1
        reasons.append(f"RSI 과매도 구간 ({today['RSI']:.1f}) → 반등 가능성")
    elif today["RSI"] > 70:
        score -= 1
        reasons.append(f"RSI 과매수 구간 ({today['RSI']:.1f}) → 조정 가능성")

    if yesterday["MACD"] < yesterday["MACD_signal"] and today["MACD"] >= today["MACD_signal"]:
        score += 1
        reasons.append("MACD가 시그널선을 상향 돌파")
    elif yesterday["MACD"] > yesterday["MACD_signal"] and today["MACD"] <= today["MACD_signal"]:
        score -= 1
        reasons.append("MACD가 시그널선을 하향 돌파")

    if score >= 2:
        signal = "매수 신호 ▲"
        simple = "지금은 '사기 좋은 시점'에 가깝습니다 📈"
        simple_detail = "최근 주가 흐름이 바닥을 다지고 오르기 시작하는 모습에 가깝습니다."
    elif score <= -2:
        signal = "매도 신호 ▼"
        simple = "지금은 '팔기 좋은 시점'에 가깝습니다 📉"
        simple_detail = "최근 주가가 너무 많이 올랐거나, 하락 흐름으로 바뀌는 모습에 가깝습니다."
    else:
        signal = "관망 (뚜렷한 신호 없음)"
        simple = "지금은 애매한 구간이라 조금 더 지켜보는 게 좋습니다 👀"
        simple_detail = "뚜렷하게 오를 신호도, 내릴 신호도 감지되지 않았습니다."

    return {
        "date": today.name.strftime("%Y-%m-%d"),
        "close": today["Close"],
        "score": score,
        "signal": signal,
        "simple": simple,
        "simple_detail": simple_detail,
        "reasons": reasons,
    }


@st.cache_data(ttl=86400)  # 하루 동안 종목 목록 재사용
def load_krx_listing():
    """KRX 전체 상장 종목 목록을 가져옵니다. (종목명 -> 종목코드 조회용)"""
    listing = fdr.StockListing("KRX")
    return listing


def resolve_code(text, listing):
    """
    입력값이 6자리 종목코드면 그대로 사용하고,
    한글 종목명이면 목록에서 검색해서 코드를 찾아줍니다.
    """
    text = text.strip()

    # 이미 6자리 숫자 코드인 경우
    if text.isdigit() and len(text) == 6:
        row = listing[listing["Code"] == text]
        name = row.iloc[0]["Name"] if not row.empty else ""
        return text, name

    # 종목명으로 검색 (정확히 일치하는 것 우선, 없으면 포함하는 것)
    exact = listing[listing["Name"] == text]
    if not exact.empty:
        row = exact.iloc[0]
        return row["Code"], row["Name"]

    partial = listing[listing["Name"].str.contains(text, na=False)]
    if not partial.empty:
        row = partial.iloc[0]
        return row["Code"], row["Name"]

    return None, None


@st.cache_data(ttl=3600)  # 1시간 동안 같은 종목 데이터는 재사용 (속도 향상)
def get_analysis(code):
    end = datetime.today()
    start = end - timedelta(days=200)
    df = fdr.DataReader(code, start, end)
    if df.empty:
        return None
    df = add_moving_averages(df)
    df = add_rsi(df)
    df = add_macd(df)
    return judge_signal(df)


# ----------------------------------------------------------------
# 2. 화면 구성
# ----------------------------------------------------------------
st.set_page_config(page_title="주식 신호 알림", page_icon="📈", layout="centered")

if not check_password():
    st.stop()

st.title("📈 나만의 주식 신호 알림")
st.caption("※ 참고용 기술적 신호이며 투자 조언이 아닙니다.")

# 종목 코드 또는 종목명 입력 (여러 개는 쉼표로 구분)
default_codes = "삼성전자, 카카오"
codes_input = st.text_input(
    "종목명 또는 종목코드 입력 (쉼표로 구분)",
    value=default_codes,
    help="예: 삼성전자, 카카오  또는  005930, 035720",
)

if st.button("신호 확인하기", type="primary"):
    items = [x.strip() for x in codes_input.split(",") if x.strip()]

    with st.spinner("종목 목록 불러오는 중..."):
        listing = load_krx_listing()

    for item in items:
        code, name = resolve_code(item, listing)

        if code is None:
            st.warning(f"[{item}] 종목을 찾을 수 없습니다. 이름이나 코드를 확인해주세요.")
            continue

        with st.spinner(f"{name or code} 분석 중..."):
            result = get_analysis(code)

        if result is None:
            st.warning(f"[{name or code}] 데이터를 가져오지 못했습니다.")
            continue

        st.subheader(f"{name}({code})" if name else code)
        st.caption(f"기준일: {result['date']}  |  종가: {result['close']:,.0f}원")

        # 쉬운 설명을 큰 글씨로 먼저 보여줌
        if "매수" in result["signal"]:
            st.success(f"### {result['simple']}")
        elif "매도" in result["signal"]:
            st.error(f"### {result['simple']}")
        else:
            st.info(f"### {result['simple']}")

        st.write(result["simple_detail"])

        # 자세한 기술적 근거는 펼쳐서 볼 수 있게
        with st.expander("왜 이런 신호인가요? (자세히 보기)"):
            st.write(f"**신호:** {result['signal']}  (점수: {result['score']})")
            if result["reasons"]:
                for r in result["reasons"]:
                    st.write(f"- {r}")
            else:
                st.write("특별한 기술적 신호가 감지되지 않았습니다.")

        st.divider()
