# market-brief-agent

A read-only AI agent that reads the SQLite database of
[funding-scanner](https://github.com/laloc64/funding-scanner) and writes a daily Markdown brief on
funding rates and open interest for BTC, ETH and SOL.

Work in progress.

## Development setup

funding-scanner is not on PyPI, so clone it next to this repository and install it first:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ../funding-scanner
pip install -e ".[dev]"
```
