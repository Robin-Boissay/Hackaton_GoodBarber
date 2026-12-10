import asyncio
import json
import os
import httpx
import httpx2
from dotenv import load_dotenv
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

load_dotenv()

SERVER_CARD_URL = "https://mcp.goodbarber.dev/.well-known/mcp/server-card.json"
MCP_HTTP_URL = os.getenv("MCP_SERVER_URL", "https://mcp.goodbarber.dev/v2/mcp")
API_KEY = os.getenv("GOODBARBER_API_KEY", "").strip()

async def fetch_public_server_card():
    """Récupère la liste officielle des outils sans authentification."""
    print(f"Téléchargement du catalogue public depuis {SERVER_CARD_URL}...")
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(SERVER_CARD_URL)
        resp.raise_for_status()
        data = resp.json()

    with open("gb_server_card.json", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    tools = data.get("tools", [])
    print(f"✅ Catalogue public sauvegardé dans 'gb_server_card.json' ({len(tools)} outils trouvés).")
    for t in tools[:15]:
        print(f"  - {t.get('name')} : {t.get('description', '')[:80]}...")

async def connect_live_mcp():
    """Se connecte en Streamable HTTP (MCP SDK v2) au serveur MCP GoodBarber."""
    print(f"Connexion Streamable HTTP vers {MCP_HTTP_URL}...")

    async with httpx2.AsyncClient(
        headers={"Authorization": f"Bearer {API_KEY}"},
        timeout=httpx2.Timeout(30.0, read=300.0)
    ) as http_client:
        transport = streamable_http_client(MCP_HTTP_URL, http_client=http_client)
        async with Client(transport) as client:
            tools_response = await client.list_tools()
            tools = tools_response.tools

            print(f"\n✅ Session MCP active ! {len(tools)} outil(s) disponibles :\n")
            catalog = []
            for tool in tools:
                catalog.append({
                    "name": tool.name,
                    "description": tool.description,
                    "inputSchema": tool.inputSchema
                })
                print(f"🔧 {tool.name}")

            with open("gb_mcp_tools_catalog.json", "w", encoding="utf-8") as f:
                json.dump(catalog, f, indent=2, ensure_ascii=False)
            print("\n📄 Schémas complets sauvegardés dans 'gb_mcp_tools_catalog.json'")

async def main():
    if API_KEY and API_KEY != "votre_cle_api_ici":
        await connect_live_mcp()
    else:
        print("ℹ️ Aucune clé API valide dans .env -> Bascule sur l'inspection du catalogue public.")
        await fetch_public_server_card()

if __name__ == "__main__":
    asyncio.run(main())