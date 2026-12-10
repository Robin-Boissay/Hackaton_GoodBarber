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
        tools = await client.list_tools()
        for t in tools.tools:
            if t.name in ("myapp_add", "myapp_change", "myapp_get_preview", "myapp_get_app"):
                print(f"\n=== {t.name} ===")
                print("DESCRIPTION:", t.description)
                print(json.dumps(t.input_schema, indent=2, ensure_ascii=False))

if __name__ == "__main__":
    asyncio.run(main())