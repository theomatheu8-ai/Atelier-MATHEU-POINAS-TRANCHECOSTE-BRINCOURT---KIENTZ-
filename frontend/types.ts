export type Issuer = {
  id: string
  name: string
  isin: string | null
  sector: string | null
  country: string | null
  currency: string | null
  close: string | null
  closeDate: string | null
  return1m: string | null
  return1y: string | null
  vsBenchmark: string | null
  vsBenchmarkSince: string | null
  marketCap: string | null
  evToEbitda: string | null
  netDebtToEbitda: string | null
  revenueGrowth: string | null
  operatingMargin: string | null
  benchmarkWeight: string | null
  fundWeight: string | null
  news: { title: string; date: string | null; publisher: string | null; url: string | null } | null
}

export type Constituent = {
  issuerId: string | null
  name: string
  weight: string
  currency: string | null
  sector: string | null
  country: string | null
  reason: string | null
}

export type Position = {
  issuerId: string
  name: string
  sector: string | null
  country: string | null
  weight: string
  benchmarkWeight: string
  activeWeight: number
}

export type Exposure = {
  key: string | null
  fundWeight: number
  benchmarkWeight: number
  activeWeight: number
}

export type ExclusionsData = {
  feed?: "rss" | "sample"
  eligible_tickers: string[]
  excluded_tickers: { ticker: string; motif: string; severity: number }[]
  alerts: { ticker: string; title: string; source: string; publishedAt: string; category: string; severity: number }[]
  weights_before: Record<string, number>
  weights_after: Record<string, number>
  parameters?: {
    selected_risks: string[]
    custom_keywords: string[]
    min_severity: number
    max_weight: number
    keep_aapl_weight?: number | null
  }
}

export type WorkshopSnapshot = {
  fund: { name: string }
  portfolio: {
    simulated: boolean
    totalWeight: number
    positions: Position[]
    exposures: { sectors: Exposure[]; countries: Exposure[] }
  }
  marketAsOf: string | null
  benchmark: {
    name: string
    asOf: string
    totalWeight: number
    matched: number
    constituents: Constituent[]
  }
  issuers: Issuer[]
  exclusions?: ExclusionsData
}
