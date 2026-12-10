import asyncio
import json
import os
from dotenv import load_dotenv
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

load_dotenv()

async def main():
    url = os.getenv("MCP_SERVER_URL", "https://mcp.goodbarber.dev/v2/4661777/mcp").strip()
    cmd = "npx.cmd" if os.name == "nt" else "npx"
    async with Client(stdio_client(StdioServerParameters(command=cmd, args=["-y", "mcp-remote", url]))) as client:
        app = await client.call_tool("myapp_get_app", {"include": ["templates"]})
        print("=== APP + TEMPLATES ===")
        print(app.content[0].text[:3500])

        pal = await client.call_tool("myapp_get_app", {"target": {"scope": "app", "part": "palette"}})
        print("\n=== PALETTE EXACT ===")
        print(pal.content[0].text[:2500])

        lst = await client.call_tool("myapp_get_app", {"target": {"scope": "page", "page": "Expositions & Musée", "part": "list"}})
        print("\n=== LISTE EXPOSITIONS ===")
        print(lst.content[0].text[:2500])

if __name__ == "__main__":
    asyncio.run(main())