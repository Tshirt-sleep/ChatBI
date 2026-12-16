import { useEffect, useRef, useState } from 'react'
import { ChevronDown, Database } from 'lucide-react'

export type SourcePickerOption = { id: string; name: string; detail?: string }

export function SourcePicker({ value, options, onChange, ariaLabel = '选择数据源', disabled = false, className = '' }: {
  value: string
  options: SourcePickerOption[]
  onChange: (next: string) => void
  ariaLabel?: string
  disabled?: boolean
  className?: string
}) {
  const [open, setOpen] = useState(false)
  const rootRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const selected = options.find((item) => item.id === value) || options[0]

  useEffect(() => {
    if (!open) return
    const closeOnOutside = (event: MouseEvent) => { if (!rootRef.current?.contains(event.target as Node)) setOpen(false) }
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { setOpen(false); triggerRef.current?.focus() }
    }
    document.addEventListener('mousedown', closeOnOutside)
    document.addEventListener('keydown', closeOnEscape)
    return () => { document.removeEventListener('mousedown', closeOnOutside); document.removeEventListener('keydown', closeOnEscape) }
  }, [open])

  if (!selected) return null
  return <div className={`dashboard-source-picker${className ? ` ${className}` : ''}${disabled ? ' is-disabled' : ''}`} ref={rootRef}>
    <button ref={triggerRef} type="button" className="dashboard-source-trigger" aria-label={ariaLabel} aria-haspopup="listbox" aria-expanded={open} disabled={disabled} onClick={() => setOpen((current) => !current)}>
      <Database size={15} /><span>{selected.name}</span><ChevronDown size={15} className={open ? 'is-open' : ''} />
    </button>
    {open && <div className="dashboard-source-menu" role="listbox" aria-label="可用数据源">
      {options.map((item) => <button key={item.id} type="button" role="option" aria-selected={item.id === value} className={item.id === value ? 'selected' : ''} onClick={() => { onChange(item.id); setOpen(false); triggerRef.current?.focus() }}>
        <Database size={14} /><span>{item.name}</span>{item.detail && <small>{item.detail}</small>}{item.id === value && <span className="dashboard-source-check">当前</span>}
      </button>)}
    </div>}
  </div>
}
