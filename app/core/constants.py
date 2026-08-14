APP_VERSION: str = "0.1.0"

# Public data source URLs
SBP_MONETARY_URL: str = "https://www.sbp.org.pk/ecodata/kibor.asp"
PBS_CPI_URL: str = "https://www.pbs.gov.pk/content/cpi"
SBP_FX_URL: str = "https://www.sbp.org.pk/ecodata/rates/m2m/M2M-Current.asp"

# PSX Data Portal (dps.psx.com.pk)
PSX_DPS_BASE_URL: str = "https://dps.psx.com.pk"
PSX_ANNOUNCEMENTS_URL: str = f"{PSX_DPS_BASE_URL}/announcements"
# Index EOD timeseries — same endpoint used by Ticklore psx-dps.provider.ts
PSX_INDEX_EOD_URL: str = f"{PSX_DPS_BASE_URL}/timeseries/eod/{{index_symbol}}"

# Shell/zombie symbols that must never surface as investable ideas.
# PSX may still list them; hygiene + discovery filters enforce exclusion.
SHELL_SYMBOL_DENYLIST: frozenset[str] = frozenset({"META"})
