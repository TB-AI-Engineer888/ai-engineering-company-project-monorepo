# `mcps` folder

This folder contains **Model Context Protocol (MCP) Servers** that expose tools, resources, and context to AI models and agents.

Each subfolder inside `mcps/` must correspond to **one specific MCP server** (for example: `database-mcp`, `github-mcp`) and include its own documentation.

- **Main purpose**: to centralize the servers that bridge the gap between AI models and the company's internal systems or data sources.
- **Recommendation**: document the tools and resources exposed by each MCP server.

> _Spanish version: [README.es.md](./README.es.md)._

## Company tools server

`src/company_mcp` exposes the incident and inventory tools over Streamable HTTP on port 8741. OAuth is MCP Auth with the local issuer in this process. FastMCP's built-in OAuth is not used.

```bash
cd mcps
MCP_BASE_URL='https://YOUR-PUBLIC-ORIGIN' uv run company-mcp
```

The MCP endpoint is `$MCP_BASE_URL/mcp`. Leave `MCP_BASE_URL` unset to use `http://127.0.0.1:8741`.
