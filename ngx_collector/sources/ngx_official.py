"""NGX official Market Data API (paid; marketdataapiv3.ngxgroup.com).

Prices from the price list (Nov 2026): EOD prices N125,000/yr, 10-year OHLCV
N300,000/yr, dividends N250,000-600,000/yr. Access needs a signed data agreement;
NGX sends the endpoint details during onboarding (marketdata@ngxgroup.com).

This is a placeholder. Once NGX sends the documentation, fill in the methods
below; nothing else in the collector needs to change.
"""
from .base import NotSupported, Source


class NgxOfficial(Source):
    name = "ngx_official"

    def _not_ready(self):
        self.api_key()  # raises NotSupported if no key is set
        if not self.settings.get("base_url"):
            raise NotSupported("ngx_official: set base_url in config.yaml after NGX onboarding")
        raise NotSupported("ngx_official: endpoints not written yet (waiting on NGX documentation)")

    def daily_prices(self):
        self._not_ready()

    def price_history(self, symbol):
        self._not_ready()

    def dividends(self, symbol):
        self._not_ready()
