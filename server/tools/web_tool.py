"""
Web Search Tool - Search the web using Tavily API
Provides real-time information from the internet in a clean, summarized format.
"""

import os
from dotenv import load_dotenv
from pathlib import Path

from logger import logger

try:
    from tavily import TavilyClient
    TAVILY_AVAILABLE = True
except ImportError:
    TAVILY_AVAILABLE = False
    logger.warning("Tavily package not installed. Run: pip install tavily-python")


# Load environment variables
env_path = Path(__file__).resolve().parent.parent / ".env"
load_dotenv(dotenv_path=env_path)


def web_search_tool_simple(query: str) -> str:
    """
    Simplified web search that returns clean text content.
    
    Uses Tavily API to search the internet and extract relevant information.
    Always returns a string (never None or raises exceptions).
    
    Args:
        query (str): Search query
        
    Returns:
        str: Combined content from top 3 results, or error message
    """
    
    if not TAVILY_AVAILABLE:
        return "WEB_ERROR: Tavily package not installed. Install with: pip install tavily-python"
    
    try:
        logger.info(f"Web search tool processing query: {query}")
        
        # Get API key from environment
        api_key = os.getenv("TAVILY_API_KEY")
        if not api_key:
            return "WEB_ERROR: TAVILY_API_KEY not found in environment variables"
        
        # Initialize Tavily client
        client = TavilyClient(api_key=api_key)
        
        # Perform search
        response = client.search(
            query=query,
            search_depth="advanced"
        )
        
        # Validate response
        if not response or "results" not in response:
            logger.warning("Empty response from Tavily API")
            return "NO_WEB_RESULTS"
        
        results = response.get("results", [])
        
        if len(results) == 0:
            logger.warning("No results found in Tavily response")
            return "NO_WEB_RESULTS"
        
        # Filter out low-quality and noisy results
        cleaned_results = []
        
        junk_keywords = [
            "enable javascript",
            "limited support",
            "cookies",
            "privacy policy",
            "terms of use",
            "browser version",
            "accept cookies",
            "cookie policy",
            "javascript disabled",
            "upgrade your browser"
        ]
        
        for r in results:
            content = r.get("content", "")
            
            # Skip empty content
            if not content:
                continue
            
            lower_content = content.lower()
            
            # Remove junk content
            if any(bad in lower_content for bad in junk_keywords):
                logger.debug(f"Filtered out junk content")
                continue
            
            # Remove very short content (likely incomplete or error messages)
            if len(content.strip()) < 100:
                logger.debug(f"Filtered out short content ({len(content)} chars)")
                continue
            
            cleaned_results.append(content)
        
        # Check if we have any cleaned results
        if not cleaned_results:
            logger.warning("All results filtered out as low-quality")
            return "NO_WEB_RESULTS"
        
        # Combine top 3 cleaned results
        final_text = "\n\n".join(cleaned_results[:3])
        
        # Check if we got any actual content
        if not final_text.strip():
            logger.warning("Results found but no content extracted")
            return "NO_WEB_RESULTS"
        
        logger.info("Web search completed successfully")
        return final_text
        
    except Exception as e:
        error_msg = f"WEB_ERROR: {str(e)}"
        logger.exception("Error in web search tool")
        return error_msg


def web_search_tool(query: str, max_results: int = 5) -> str:
    """
    Detailed web search that returns formatted results with sources.
    
    Args:
        query (str): Search query
        max_results (int): Maximum number of results to include (default: 5)
        
    Returns:
        str: Formatted search results with titles, content, and sources
    """
    
    if not TAVILY_AVAILABLE:
        return "WEB_ERROR: Tavily package not installed"
    
    try:
        logger.info(f"Web search tool (detailed) processing query: {query}")
        
        api_key = os.getenv("TAVILY_API_KEY")
        if not api_key:
            return "WEB_ERROR: TAVILY_API_KEY not found in environment variables"
        
        client = TavilyClient(api_key=api_key)
        
        response = client.search(
            query=query,
            search_depth="advanced",
            max_results=max_results
        )
        
        if not response or "results" not in response:
            return "NO_WEB_RESULTS"
        
        results = response.get("results", [])
        
        if not results:
            return "NO_WEB_RESULTS"
        
        # Build formatted output
        output_lines = [f"Search Results for: {query}\n"]
        output_lines.append("=" * 60 + "\n")
        
        for idx, result in enumerate(results, 1):
            title = result.get("title", "No title")
            content = result.get("content", "No content available")
            url = result.get("url", "")
            
            output_lines.append(f"{idx}. {title}")
            output_lines.append(f"   {content}")
            if url:
                output_lines.append(f"   Source: {url}")
            output_lines.append("")  # Empty line for spacing
        
        # Add answer summary if available
        if "answer" in response:
            output_lines.append("=" * 60)
            output_lines.append("Summary:")
            output_lines.append(response["answer"])
        
        formatted_output = "\n".join(output_lines)
        
        logger.info("Web search completed successfully")
        return formatted_output
        
    except Exception as e:
        error_msg = f"WEB_ERROR: {str(e)}"
        logger.exception("Error in web search tool (detailed)")
        return error_msg
