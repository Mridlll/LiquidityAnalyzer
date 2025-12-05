# DEX Liquidity & Slippage Analyzer

A self-hosted Python tool for analyzing orderbook liquidity and estimating slippage across multiple perp DEXes.

**No API keys required** - all DEXes use public endpoints.

## Supported DEXes

| DEX | Taker Fee | Notes |
|-----|-----------|-------|
| Hyperliquid | 4.5 bps | Largest perp DEX |
| Paradex | 0 bps | StarkNet-based |
| Extended | 2.5 bps | x10 exchange |
| Lighter | 0 bps | ZK-powered |
| Aster | 4 bps | Multi-chain |

## Features

- **Multi-DEX Orderbook Analysis**: Compare liquidity across 5 perp DEXes
- **Real-time Slippage Estimation**: Calculate expected slippage for order sizes $10k - $1M
- **Depth Analysis**: View liquidity at different price levels (0.1% - 5%)
- **Bid/Ask Imbalance Detection**: Spot one-sided orderbooks
- **Cross-DEX Comparison**: Find best execution venue automatically
- **Discord Alerts**: Get notified of unusual liquidity conditions
- **Multiple Output Formats**: Table, JSON, CSV

## Installation

```bash
pip install aiohttp
```

## Usage

### Single Scan
```bash
# Scan default symbols (top 20)
python liquidity_analyzer.py

# Scan specific symbols
python liquidity_analyzer.py --symbols BTC,ETH,SOL,ARB
```

### Continuous Monitoring
```bash
# Monitor every 60 seconds (default)
python liquidity_analyzer.py --continuous

# Custom interval (30 seconds)
python liquidity_analyzer.py --continuous --interval 30

# With Discord alerts
python liquidity_analyzer.py --continuous --webhook https://discord.com/api/webhooks/...
```

### Cross-DEX Comparison
```bash
# Compare BTC liquidity across all DEXes
python liquidity_analyzer.py --cross-exchange BTC
```

### Use Specific DEXes
```bash
# Only use Hyperliquid and Paradex
python liquidity_analyzer.py --exchanges hyperliquid,paradex
```

### Output Formats
```bash
# Table format (default)
python liquidity_analyzer.py --format table

# JSON output
python liquidity_analyzer.py --format json --symbols BTC,ETH

# CSV for spreadsheets
python liquidity_analyzer.py --format csv > liquidity.csv
```

## Configuration Options

| Flag | Description | Default |
|------|-------------|---------|
| `--symbols, -s` | Comma-separated symbols | Top 20 coins |
| `--continuous, -c` | Run continuous monitoring | False |
| `--interval, -i` | Scan interval in seconds | 60 |
| `--format, -f` | Output format (table/json/csv) | table |
| `--cross-exchange, -x` | Cross-DEX comparison for symbol | - |
| `--exchanges, -e` | DEXes to use | all 5 |
| `--webhook` | Discord webhook URL | - |
| `--order-sizes` | Order sizes to calculate | 10k-500k |
| `--verbose, -v` | Enable debug logging | False |
| `--no-history` | Don't save history to file | False |

## Alert Types

1. **HIGH_SLIPPAGE**: Slippage exceeds threshold for $100k order
2. **LIQUIDITY_DROP**: Liquidity decreased significantly since last scan
3. **IMBALANCE**: Extreme bid/ask imbalance detected
4. **WIDE_SPREAD**: Spread exceeds normal range

## Example Output

```
==========================================================================================
LIQUIDITY SCAN - 2025-12-05 16:18:40 UTC
==========================================================================================

ALERTS:
  - [BTC] BID heavy: 64.0% imbalance

Symbol   DEX                 Price   Spread   Fee    Imbal       Bid$       Ask$  Slip100k
-----------------------------------------------------------------------------------------------
BTC      hyperliquid    89162.0000   0.011%   4.5   +64.0% 16,819,779 3,691,772    0.054%
ETH      hyperliquid     3061.9500   0.003%   4.5   -16.9% 4,854,829 6,831,364    0.047%
SOL      hyperliquid      133.7550   0.007%   4.5    +6.4% 5,914,527 5,200,534    0.069%
-----------------------------------------------------------------------------------------------
Scanned 3 symbols | 1 alerts | Fee = taker fee in bps
```

## Cross-DEX Output

```json
{
  "symbol": "BTC",
  "dexes": {
    "hyperliquid": {"mid_price": 89234.5, "slippage_100k": {"buy_slippage_pct": 0.0456}},
    "paradex": {"mid_price": 89208.8, "slippage_100k": {"buy_slippage_pct": 0.0032}},
    "extended": {"mid_price": 89223.5, "slippage_100k": {"buy_slippage_pct": 0.0413}},
    "lighter": {"mid_price": 89152.3, "slippage_100k": {"buy_slippage_pct": 0.0058}},
    "aster": {"mid_price": 89145.8, "slippage_100k": {"buy_slippage_pct": 0.0401}}
  },
  "best_execution": "paradex",
  "best_cost_pct": 0.0032
}
```

## Credits

Based on [algoliquidite](https://github.com/i-ghz/algoliquidite) concepts.

## License

Free to use. No warranty.
