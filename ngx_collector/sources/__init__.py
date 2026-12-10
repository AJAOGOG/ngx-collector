from .ngnmarket import NgnMarket
from .stockanalysis import StockAnalysis
from .stockanalysis_fin import StockAnalysisFinancials
from .dmo import Dmo
from .cbn import Cbn
from .ngx_official import NgxOfficial
from .eodhd import Eodhd

REGISTRY = {cls.name: cls for cls in (NgnMarket, StockAnalysis, StockAnalysisFinancials, Dmo, Cbn, NgxOfficial, Eodhd)}
