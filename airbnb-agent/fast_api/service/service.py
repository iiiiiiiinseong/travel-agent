import asyncio
import json
import logging
import os
from textwrap import dedent
from typing import Dict, List

from agno.agent import Agent
from agno.models.openai import OpenAIChat
from agno.tools.mcp import MultiMCPTools

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")
LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.2"))
LLM_API_KEY = os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY")

from pydantic import BaseModel, Field

class AirbnbEntity(BaseModel):
    name: str = Field(..., description="Name of the accommodation or listing.")
    price: str = Field(..., description="Total price of the stay (e.g., ₩189,000).")
    duration: str = Field(..., description="Length of stay, typically in nights (e.g., 3 nights, 4 days).")
    location: str = Field(..., description="Description of the location, including nearby landmarks (e.g., 5-minute walk from Hongdae Station).")
    url: str = Field(..., description="Direct booking page URL of the Airbnb listing.")

def flatten_airbnb_result(raw_payload: str):
    data = json.loads(raw_payload)
    logging.info(data)

    flattened = []

    for value in data.values():
        if isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    flattened.append(
                        {
                            "name": item.get("name", ""),
                            "price": item.get("price", ""),
                            "duration": item.get("duration", ""),
                            "location": item.get("location", ""),
                            "url": item.get("url", ""),
                        }
                    )

    return flattened





async def run_airbnb_mcp(destination: str):
    """
    단순 Airbnb MCP 테스트용 함수
    """
    try:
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

        airbnb_agent = Agent(
            name="Airbnb MCP Test Agent",
            role="Fetch Airbnb listings only",
            model=OpenAIChat(
                id=LLM_MODEL,
                api_key=LLM_API_KEY,
                temperature=LLM_TEMPERATURE,
            ),
            description=dedent(
                """\
                You are a simple agent that fetches Airbnb listings for a given destination.
                Only use Airbnb MCP.
                """
            ),
            output_schema=AirbnbEntity,
            use_json_mode=True,
            tools=[mcp_tools],
            markdown=True,
        )

        prompt = f"""Lists available Airbnb options, including actual prices and availability, for {destination} from 2025-11-01 to 2025-11-05.
Accommodations in an location will be searched for up to 3 properties that best match your request.
Include a link to the reservation details page.

Return the Airbnb listings in JSON format **as a flat list**.
Each listing must exactly match this schema:
{{
  "name": "...",
  "price": "...",
  "duration": "...",
  "location": "...",
  "url": "..."
}}
"""

        response = await airbnb_agent.arun(prompt)
        result = flatten_airbnb_result(response.content)
        return result

    finally:
        await mcp_tools.close()


def run_airbnb(destination: str):
    """동기 실행용 래퍼."""
    return asyncio.run(run_airbnb_mcp(destination))