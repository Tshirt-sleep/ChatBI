import { useEffect, useRef, useState } from 'react'
import { RotateCcw } from 'lucide-react'
import type { QueryResult } from './api'

declare global {
  interface Window {
    AMap?: any
    _AMapSecurityConfig?: { serviceHost: string }
  }
}

type RegionRow = { label: string; value: number; index: number }
type Props = {
  rows: RegionRow[]
  max: number
  metric: QueryResult['metrics'][string]
  selected: string
  onSelect: (value: string) => void
}

const regionCenters: Record<string, [number, number]> = {
  东北: [125.32, 43.9],
  华北: [116.4, 39.9],
  西北: [103.83, 36.06],
  华东: [121.47, 31.23],
  华中: [114.3, 30.6],
  西南: [104.07, 30.67],
  华南: [113.26, 23.13],
}

const regionColors: Record<string, string> = {
  东北: '#3976c5',
  华北: '#d46a52',
  西北: '#8a63bd',
  华东: '#e19a32',
  华中: '#36a18a',
  西南: '#4e91a8',
  华南: '#cf5d8b',
}

const provinceRegions: Record<string, string> = {
  东北: '辽宁省,吉林省,黑龙江省',
  华北: '北京市,天津市,河北省,山西省,内蒙古自治区',
  西北: '陕西省,甘肃省,青海省,宁夏回族自治区,新疆维吾尔自治区',
  华东: '上海市,江苏省,浙江省,安徽省,福建省,江西省,山东省,台湾省',
  华中: '河南省,湖北省,湖南省',
  西南: '重庆市,四川省,贵州省,云南省,西藏自治区',
  华南: '广东省,广西壮族自治区,海南省,香港特别行政区,澳门特别行政区',
}

const provinceColors = Object.fromEntries(
  Object.entries(provinceRegions).flatMap(([region, provinces]) =>
    provinces.split(',').map((province) => [province, regionColors[region]]),
  ),
) as Record<string, string>

const provinceFill = (data: { NAME_CHN?: string }) => provinceColors[data.NAME_CHN || ''] || '#eeeaf4'

let amapPromise: Promise<any> | null = null

function loadAmap(key: string) {
  if (window.AMap) return Promise.resolve(window.AMap)
  if (amapPromise) return amapPromise
  amapPromise = new Promise((resolve, reject) => {
    // Keep the security code on the Vite server. The browser calls the same-origin
    // proxy, which appends jscode before forwarding requests to AMap.
    window._AMapSecurityConfig = { serviceHost: `${window.location.origin}/_AMapService` }
    const script = document.createElement('script')
    script.src = `https://webapi.amap.com/maps?v=2.0&key=${encodeURIComponent(key)}&plugin=AMap.Scale,AMap.ToolBar`
    script.async = true
    script.onload = () => resolve(window.AMap)
    script.onerror = () => {
      amapPromise = null
      reject(new Error('高德地图加载失败，请检查网络、Key 和调用来源设置。'))
    }
    document.head.appendChild(script)
  })
  return amapPromise
}

const valueText = (value: number, unit: string) => unit === 'CNY'
  ? `¥${value.toLocaleString('zh-CN', { maximumFractionDigits: 0 })}`
  : value.toLocaleString('zh-CN')

export function AmapRegionMap({ rows, max, metric, selected, onSelect }: Props) {
  const containerRef = useRef<HTMLDivElement>(null)
  const mapRef = useRef<any>(null)
  const markersRef = useRef<any[]>([])
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [mapReady, setMapReady] = useState(false)
  const key = import.meta.env.VITE_AMAP_KEY as string | undefined

  useEffect(() => {
    let cancelled = false
    if (!key) {
      setError('尚未配置高德地图 Key。请在项目根目录 .env 添加 VITE_AMAP_KEY 和 AMAP_SECURITY_JS_CODE，然后重启前端。部署到 Render 时，请在服务环境变量中设置这两个值并重新部署。')
      setLoading(false)
      return
    }
    void loadAmap(key).then((AMap) => {
      if (cancelled || !containerRef.current) return
      const map = new AMap.Map(containerRef.current, {
        viewMode: '2D',
        zoom: 4.2,
        center: [104.1, 35.8],
        scrollWheel: true,
        dragEnable: true,
        doubleClickZoom: true,
        resizeEnable: true,
        mapStyle: 'amap://styles/whitesmoke',
      })
      mapRef.current = map
      map.addControl(new AMap.Scale())
      map.addControl(new AMap.ToolBar({ position: 'RB' }))
      AMap.plugin(['AMap.DistrictLayer'], () => {
        if (cancelled || !mapRef.current) return
        try {
          const provinceLayer = new AMap.DistrictLayer.Country({
            SOC: 'CHN',
            depth: 1,
            zIndex: 8,
            styles: {
              fill: provinceFill,
              'province-stroke': '#ffffff',
            },
          })
          map.add(provinceLayer)
        } catch {
          // The basemap and region data remain usable if the optional boundary layer is unavailable.
        }
        setLoading(false)
        setMapReady(true)
      })
    }).catch((cause: unknown) => {
      if (!cancelled) {
        setError(cause instanceof Error ? cause.message : '高德地图加载失败。')
        setLoading(false)
      }
    })
    return () => {
      cancelled = true
      mapRef.current?.destroy()
      mapRef.current = null
      markersRef.current = []
      setMapReady(false)
    }
  }, [key])

  useEffect(() => {
    const map = mapRef.current
    const AMap = window.AMap
    if (!mapReady || !map || !AMap) return
    if (markersRef.current.length) map.remove(markersRef.current)
    markersRef.current = rows.flatMap((row) => {
      const center = regionCenters[row.label]
      if (!center) return []
      const relative = Math.sqrt(Math.max(0, row.value) / Math.max(max, 1))
      const size = Math.round(42 + relative * 28)
      const node = document.createElement('button')
      node.type = 'button'
      node.className = `amap-region-marker${selected === row.label ? ' selected' : ''}`
      node.style.width = `${size}px`
      node.style.height = `${size}px`
      node.style.backgroundColor = regionColors[row.label] || '#6950a8'
      node.setAttribute('aria-label', `${row.label}，${metric?.label || '指标'} ${valueText(row.value, metric?.unit || 'CNY')}`)
      const name = document.createElement('strong')
      name.textContent = row.label
      const value = document.createElement('small')
      value.textContent = valueText(row.value, metric?.unit || 'CNY')
      node.append(name, value)
      node.addEventListener('click', () => onSelect(row.label))
      return [new AMap.Marker({
        position: center,
        content: node,
        anchor: 'center',
        zIndex: 100 + row.index,
        title: `${row.label}经营汇总（示意定位）`,
      })]
    })
    map.add(markersRef.current)
  }, [mapReady, rows, max, metric, selected, onSelect])

  return <div className="amap-region-layout">
    <div className="amap-region-frame">
      <div ref={containerRef} className="amap-region-canvas" aria-label="中国省级行政区地图，圆点显示七大区汇总值" />
      {(loading || error) && <div className={`amap-region-state${error ? ' is-error' : ''}`}>{error || '正在加载地图…'}</div>}
      {mapReady && <button className="amap-region-reset" type="button" onClick={() => mapRef.current?.setZoomAndCenter(4.2, [104.1, 35.8])}><RotateCcw size={13} />重置视图</button>}
    </div>
    <div className="amap-region-legend">
      <strong>{metric?.label || '指标'} · 七大区汇总</strong>
      <div className="region-map-legend-list">{Object.entries(regionColors).map(([region, color]) => <span key={region}><i className="region-map-dot" style={{ backgroundColor: color }} />{region}</span>)}</div>
      <small>圆点颜色区分地区，大小表示指标汇总值。位置为示意定位；点击圆点筛选大区。当前数据没有省份级指标。</small>
    </div>
  </div>
}
