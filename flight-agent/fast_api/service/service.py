import asyncio
import subprocess
from agno.agent import Agent
from agno.tools.mcp import MultiMCPTools
from agno.models.openai import OpenAIChat
from .tools.search_googleflight import search_google_flights
from textwrap import dedent
import json
import os
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")
LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.2"))
LLM_API_KEY = os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY")

from pydantic import BaseModel, Field

async def run_flight_mcp():
    try:
        google_flight_agent = Agent(
            name="Google Flight MCP Agent",
            role="Get flights that fit your needs",
            model=OpenAIChat(
                id=LLM_MODEL,
                api_key=LLM_API_KEY,
                temperature=LLM_TEMPERATURE,
            ),
            description=dedent(
                """\
                You are an AI specialized in flights search that uses the given information to find the right flights.

                You have access to:
                ✈️ Real-time flight search and pricing data through the Search Google Flights MCP,
                allowing you to find available flights, compare airlines, and check schedules.

                Always search for flights that meet your needs without requiring additional information or explanations.
                If information is missing, use your best judgment and available tools to fill in the gaps.
                """
            ),
            instructions=[
                "Important: Don't ask questions or ask for clarification. Search for flights that best match your requirements.",
                "Use all available tools to thoroughly research flights and gather up-to-date information.",
                "Find suitable flight options using Google Flights MCP",
                "Be sure to include your google flight direct link for easy booking.",
                "Use all available tools proactively without asking for permission",
                "Run a complete and detailed flights search with one response, no additional questions required."
            ],
            use_json_mode=True,
            tools=[search_google_flights],
            markdown=True,
        )

        prompt = f"""Please search for the cheapest flights using the information provided above.
Use the `google_flights_search` tool to find the best available options.
Include all relevant flight details provided in the result.

I want to search for a flight from ICN (Incheon International Airport) to KIX (Kansai International Airport) on November 18, 2025.
"""
  
        response = await google_flight_agent.arun(prompt)
        result = response.content
        logging.info(f"\n\n\n\n result :: {result}")
        return result
        
    except Exception as e:
        logging.error("Error running flight MCP: %s", e)
        return None


def run_flight():
    """
    동기용 wrapper
    """
    return asyncio.run(run_flight_mcp())