import { ButtonHTMLAttributes, InputHTMLAttributes, ReactNode, useEffect, useRef } from 'react'

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & { variant?: 'primary' | 'soft' | 'outline' }

export function Button({ variant = 'soft', className = '', ...props }: ButtonProps) {
  return <button className={`button button-${variant} ${className}`.trim()} {...props} />
}

export function TextInput(props: InputHTMLAttributes<HTMLInputElement>) {
  return <input className={`ui-text-input ${props.className || ''}`.trim()} {...props} />
}

export function Card({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <section className={`card-surface ${className}`.trim()}>{children}</section>
}

export function PageContainer({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <div className={`page-content ${className}`.trim()}>{children}</div>
}

export function Notice({ children, tone = 'info' }: { children: ReactNode; tone?: 'info' | 'success' | 'warning' | 'error' }) {
  return <div className={`ui-notice ui-notice-${tone}`} role={tone === 'error' ? 'alert' : 'status'}>{children}</div>
}

export function LoadingState({ label = '正在加载…' }: { label?: string }) {
  return <div className="ui-state" role="status"><span className="spinner" />{label}</div>
}

export function EmptyState({ title, description, action }: { title: string; description?: string; action?: ReactNode }) {
  return <div className="ui-state ui-empty-state"><strong>{title}</strong>{description && <p>{description}</p>}{action}</div>
}

export function ErrorState({ title = '暂时无法加载', description, onRetry }: { title?: string; description?: string; onRetry?: () => void }) {
  return <div className="ui-state ui-error-state" role="alert"><strong>{title}</strong>{description && <p>{description}</p>}{onRetry && <Button onClick={onRetry}>重试</Button>}</div>
}

export function Dialog({ open, title, children, onClose }: { open: boolean; title: string; children: ReactNode; onClose: () => void }) {
  const dialogRef = useRef<HTMLElement>(null)
  useEffect(() => {
    if (!open) return
    const previousFocus = document.activeElement
    dialogRef.current?.focus()
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
      if (event.key === 'Tab' && dialogRef.current) {
        const focusable = dialogRef.current.querySelectorAll<HTMLElement>('button:not(:disabled),a[href],input:not(:disabled),[tabindex="0"]')
        if (!focusable.length) { event.preventDefault(); dialogRef.current.focus(); return }
        const first = focusable[0]
        const last = focusable[focusable.length - 1]
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus() }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus() }
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => {
      window.removeEventListener('keydown', onKeyDown)
      if (previousFocus instanceof HTMLElement) previousFocus.focus()
    }
  }, [open, onClose])
  if (!open) return null
  return <div className="ui-dialog-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose() }}>
    <section ref={dialogRef} className="ui-dialog card-surface" role="dialog" aria-modal="true" aria-labelledby="ui-dialog-title" tabIndex={-1}>
      <div className="ui-dialog-heading"><h2 id="ui-dialog-title">{title}</h2><button className="icon-button" aria-label="关闭对话框" onClick={onClose}>×</button></div>
      <div>{children}</div>
    </section>
  </div>
}
