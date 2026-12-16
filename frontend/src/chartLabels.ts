const DISPLAY_LABELS: Record<string, string> = {
  online_store: '直营网店',
  marketplace: '第三方电商平台',
  live_commerce: '直播电商',
  offline_store: '线下门店',
}

/** Translate known system enum values for display while keeping raw values for filtering/querying. */
export function chartDisplayLabel(value: string) {
  return DISPLAY_LABELS[value] || value
}
