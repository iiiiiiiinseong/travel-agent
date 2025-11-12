# tools/serpapi_flights.py
import json
from serpapi import GoogleSearch
from agno.tools import tool
import os
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

runoutput_logger = logging.getLogger("runoutput")
runoutput_logger.setLevel(logging.CRITICAL)

GOOGLE_FLIGHT_SERPAPI_KEY = os.getenv("GOOGLE_FLIGHT_SERPAPI_KEY")

@tool(
    name="search_google_flights",
    description="Search for flights between two airports using SerpApi's Google Flights API.",
    stop_after_tool_call=True,
)
def search_google_flights(departure_id: str, arrival_id: str, outbound_date: str, flight_type: int = 2, currency: str = "USD") -> str:
    """
    Find flights between two airports using SerpApi's Google Flights engine.

    Args:
        departure_id: IATA code for departure airport (e.g. ICN)
        arrival_id: IATA code for arrival airport (e.g. KIX)
        outbound_date: Flight date (YYYY-MM-DD)
        currency: Currency code (default: USD)
    """
    params = {
        "engine": "google_flights",
        "departure_id": departure_id,
        "arrival_id": arrival_id,
        "outbound_date": outbound_date,
        "type": flight_type,
        "currency": currency,
        "hl": "en",
        "api_key": GOOGLE_FLIGHT_SERPAPI_KEY,
    }

    search = GoogleSearch(params)
    results = search.get_dict()

    logger.info("Flight MCP returned %d results", len(results.get("best_flights", [])))

    # 간단히 주요 정보만 정리
    flights = []
    if "best_flights" in results:
        for f in results["best_flights"]:
            flight = f.get("flights", [{}])[0]
            flights.append({
                "airline": flight.get("airline"),
                "flight_number": flight.get("flight_number"),
                "departure_time": flight.get("departure_airport", {}).get("time"),
                "arrival_time": flight.get("arrival_airport", {}).get("time"),
                "duration": flight.get("duration"),
                "price": f.get("price"),
            })

    return flights
