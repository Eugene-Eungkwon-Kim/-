"""국토부 API 키를 읽는 환경변수 이름. 진단 도구가 requests 없이도 쓰도록 표준 라이브러리만 둔다."""

KEY_ENV_VARS = ("DATAGOVKR_DECODING_KEY", "KOREA_API_KEY", "RTMS_SERVICE_KEY",
                "DATA_GO_KR_SERVICE_KEY", "PUBLIC_DATA_SERVICE_KEY")
