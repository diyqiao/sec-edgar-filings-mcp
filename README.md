# SEC EDGAR Filings & XBRL Financials MCP Server

Zero-proxy Model Context Protocol (MCP) server and Apify Actor built in pure Python 3.12 standard library using official US SEC EDGAR public JSON endpoints (`www.sec.gov` & `data.sec.gov`) with compliant User-Agent identification and gzip decompression.

- **Apify Store (Pay-Per-Event)**: [breathtaking_tourist/sec-edgar-filings-mcp](https://apify.com/breathtaking_tourist/sec-edgar-filings-mcp)
- **Hosted Standby MCP Endpoint**: `https://breathtaking-tourist--sec-edgar-filings-mcp.apify.actor/mcp`
- **Companion Research Suites**: [FundingEdge Tools](https://fundingedgetools.com/) · [PolyEdge Tools](https://polyedgelab.com/)

## Tools & Pay-Per-Event Pricing

| MCP Tool | Price / Call | What It Does |
| :--- | :--- | :--- |
| `search_sec_company` | `$0.001` | Matches tickers, company names, or CIK digits against SEC `company_tickers.json`. |
| `get_sec_filings` | `$0.003` | Fetches recent filings (10-K, 10-Q, 8-K, S-1, DEF 14A) with direct Archive URLs and 8-K item codes. |
| `get_company_xbrl_metrics` | `$0.004` | Extracts latest & prior US GAAP XBRL financials (revenue, net income, operating income, assets, equity, cash, EPS, OCF, debt) plus YoY% and derived margins. |

## Quick MCP Client Config (HTTP JSON-RPC 2.0)

```json
{
  "mcpServers": {
    "sec-edgar-filings": {
      "url": "https://breathtaking-tourist--sec-edgar-filings-mcp.apify.actor/mcp",
      "headers": {
        "Authorization": "Bearer <YOUR_APIFY_TOKEN>"
      }
    }
  }
}
```

## Local Run & Tests

```bash
python -m unittest discover -s tests -v
MCP_STANDBY_MODE=1 PORT=8080 python -m src.main
```

Public SEC filing data only. Not investment advice.
