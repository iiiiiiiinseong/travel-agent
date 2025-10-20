import requests
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def call_airbnb(text: str):
    try:
        resp = requests.post(
            "http://airbnb-agent:6000/process",  # Docker 네트워크 이름 사용
            json={"text": text}
        )
        logger.info(f"Response from airbnb-agent: {resp.json()}")
        return resp.json()
    except Exception as e:
        logger.error(f"Error calling airbnb-agent: {e}")
        return {"error": str(e)}
