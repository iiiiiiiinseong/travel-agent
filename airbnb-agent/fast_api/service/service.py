import asyncio
from agno.agent import Agent
from agno.tools.mcp import MultiMCPTools
from agno.tools.googlesearch import GoogleSearchTools
from agno.models.openai import OpenAIChat
from textwrap import dedent
import json
import os
import logging
import requests

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")
LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.2"))
LLM_API_KEY = os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY")
GOOGLE_MAPS_API_KEY = os.getenv("GOOGLE_MAPS_API_KEY")

from pydantic import BaseModel, Field

class AirbnbEntity(BaseModel):
    name: str = Field(..., description="Name of the accommodation or listing.")
    price: str = Field(..., description="Total price of the stay (e.g., ₩189,000).")
    duration: str = Field(..., description="Length of stay, typically in nights (e.g., 3 nights, 4 days).")
    location: str = Field(..., description="Description of the location, including nearby landmarks (e.g., 5-minute walk from Hongdae Station).")
    url: str = Field(..., description="Direct booking page URL of the Airbnb listing.")
    description: str = Field("", description="Detailed information about the accommodation.")
    amenities: str = Field("", description="List of amenities available at the accommodation.")
    houserule: str = Field("", description="House rules of the accommodation.")
    avgrating: str = Field("", description="Average rating and number of reviews.")

def flatten_airbnb_result(data):
    data = json.loads(data)
    logging.info(data)

    flattened = []
    for value in data.values():
        if isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    # key-value를 그대로 복사
                    flattened.append({k: v for k, v in item.items() if v != ""})
    return flattened

async def run_airbnb_mcp(request):

    url = f"https://maps.googleapis.com/maps/api/place/findplacefromtext/json?input={request.destination}&inputtype=textquery&fields=place_id&key={GOOGLE_MAPS_API_KEY}"
    response = requests.get(url)
    data = response.json()
    place_id = data['candidates'][0]['place_id'] if data['candidates'] else None
    logging.info(place_id)
    """
    단순 Airbnb MCP 테스트용 함수
    """
    try:
        mcp_tools = MultiMCPTools(
            [
                "npx -y @openbnb/mcp-server-airbnb --ignore-robots-txt",
            ],
            env={
                "GOOGLE_MAPS_API_KEY": GOOGLE_MAPS_API_KEY,
            },
            timeout_seconds=60,
        )

        mcp_tools.debug = True

        await mcp_tools.connect()

        airbnb_agent = Agent(
            name="Airbnb MCP Agent",
            role="Get accommodations that fit your needs",
            model=OpenAIChat(
                id=LLM_MODEL,
                api_key=LLM_API_KEY,
                temperature=LLM_TEMPERATURE,
            ),
            description=dedent(
                """\
                You are an AI specialized in accommodation search that uses the given information to find the right accommodation.

                You have access to:
                🏨 Airbnb listings with real availability and current pricing
                🗺️ Google Maps MCP for location services, directions, distance calculations, and local navigation
                🔍 Web search capabilities for current information, reviews, and travel updates

                Always search for properties that meet your needs without requiring additional information or explanations.
                Use Google Maps MCP extensively to search for properties.
                If information is missing, use your best judgment and available tools to fill in the gaps.
                """
            ),
            instructions=[
                "Important: Don't ask questions or ask for clarification. Search for properties that best match your requirements.",
                "Use all available tools to thoroughly research properties and gather up-to-date information.",
                "Find suitable accommodation options within the budget using Airbnb MCP with real prices and availability",
                "Be sure to include your Airbnb direct link for easy booking.",
                "Use Google Maps MCP extensively to find accommodations that meet your needs.",
                "Calculate accurate estimated costs for every aspect of your accommodation and ensure our recommendations fit your budget.",
                "Use all available tools proactively without asking for permission",
                "Run a complete and detailed accommodation search with one response, no additional questions required."
            ],
            output_schema=AirbnbEntity,
            use_json_mode=True,
            tools=[mcp_tools, GoogleSearchTools()],
            markdown=True,
        )

        prompt = f"""
        destination: {request.destination}
        adults: {request.adults}
        checkin: {request.checkin}
        checkout: {request.checkout}
        place_Id: {place_id}
        
Please search for accommodations using the information provided above.
Accommodations in an location will be searched for up to 3 properties that best match your request.
Include a link to the reservation details page.
Be sure to only look for accommodations in that area.

Return the Airbnb listings in JSON format **as a flat list**.
Each listing must exactly match this schema:
{{
  "name": "...",
  "price": "...",
  "duration": "...",
  "location": "...",
  "url": "...",
  "description": "...",
  "amenities": "...",
  "houserule": "...",
  "avgrating": "..."
}}

location field, enter location information including coordinates and neighborhood details.

Please fill in the following fields using the Details tool.
In the description field, write detailed information about your accommodation.
In the avgrating field, enter the rating items provided in the detailed tool.
fill in all information in the Amenities field without omitting any information.
"""
  
        response = await airbnb_agent.arun(prompt)
        result = flatten_airbnb_result(response.content)
        return result

    finally:
        await mcp_tools.close()


def run_airbnb(request: str):
    """
    동기용 wrapper
    """
    return asyncio.run(run_airbnb_mcp(request))