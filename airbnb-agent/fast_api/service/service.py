# airbnb-agent/app/service/airbnb_service.py

def process_text(text: str) -> str:
    """
    전달받은 텍스트를 처리하는 간단한 서비스 함수
    현재는 단순히 대문자로 변환
    """
    return text.upper()

# airbnb-agent/app/service/airbnb_service.py

import asyncio
from agno.agent import Agent
from agno.tools.mcp import MultiMCPTools
from agno.models.google import Gemini
from textwrap import dedent
import os
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


async def run_airbnb_mcp(destination: str):
    """
    단순 Airbnb MCP 테스트용 함수
    """
    gemini_key = "AIzaSyCIZZ6gzr9IOQbn8agQvcTmiJ7_udVHldU"
    try:
        # # Airbnb MCP와 Google Maps MCP 환경 변수 설정
        # os.environ["GOOGLE_MAPS_API_KEY"] = google_maps_key

        # Airbnb MCP만 연결
        mcp_tools = MultiMCPTools(
            [
                "npx -y @openbnb/mcp-server-airbnb --ignore-robots-txt",
            ],
            # env={
            #     "GOOGLE_MAPS_API_KEY": google_maps_key,
            # },
            timeout_seconds=60,
        )

        await mcp_tools.connect()

        # Airbnb 전용 Agent
        airbnb_agent = Agent(
            name="Airbnb MCP Test Agent",
            role="Fetch Airbnb listings only",
            model=Gemini(id="gemini-2.0-flash", api_key=gemini_key),
            description=dedent(
                """\
                You are a simple agent that fetches Airbnb listings for a given destination.
                Only use Airbnb MCP.
                """
            ),
            tools=[mcp_tools],
            # markdown=True,
            markdown=False,
        )

        # 테스트 prompt
        prompt = f"""Lists available Airbnb options, including actual prices and availability, for {destination} from 2025-11-01 to 2025-11-05.
Accommodations in an location will be searched for up to 3 properties that best match your request.
Include a link to the reservation details page.
I will be staying in Seoul from 2025 October 25th to 28th.
"""
#List available Airbnb options for {destination} with real prices and availability.

# Return the found accommodation information in JSON format.

# **JSON SCHEMA EXAMPLE (Follow this exactly):**
# {{
#   "result": [
#     {{
#       "name": "...",
#       "price": "...",
#       "duration": "...",
#       "location": "...",
#       "url": "..."
#     }},
# }}

        response = await airbnb_agent.arun(prompt)

        return response.content

    finally:
        await mcp_tools.close()


def run_airbnb(destination: str):
    """
    동기용 wrapper
    """
    return asyncio.run(run_airbnb_mcp(destination))