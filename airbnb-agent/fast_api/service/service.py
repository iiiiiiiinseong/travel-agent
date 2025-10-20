# airbnb-agent/app/service/airbnb_service.py

def process_text(text: str) -> str:
    """
    전달받은 텍스트를 처리하는 간단한 서비스 함수
    현재는 단순히 대문자로 변환
    """
    return text.upper()
