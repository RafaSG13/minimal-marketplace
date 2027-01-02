/** The animated logo: the colours of its gradient flow through the art. */
import { type Drawn, useClock, useColors } from "minimal/ui"
import { useRef } from "react"

type Props = {
  /** Two rows of pixels are one of text; each character is a key of `palette` or "." for nothing. */
  art: string[]
  palette: Record<string, string>
  /** The keys whose colours move, in order. */
  flows: string[]
  fps: number
  align: "left" | "center" | "right"
  paused: boolean
  version: string
}

const SIDES = { left: "flex-start", center: "center", right: "flex-end" } as const

export function Logo({ art, palette, flows, fps, align, paused, version }: Drawn<Props>) {
  const color = useColors()
  const phase = useRef(0)
  const last = useRef(0)
  const now = useClock(fps, !paused)
  if (now !== last.current) {
    last.current = now
    phase.current += 1
  }
  const of = (key: string | undefined) => {
    const at = key === undefined ? -1 : flows.indexOf(key)
    const value = palette[at < 0 ? (key ?? ".") : flows[(at + phase.current) % flows.length]!]
    return value?.startsWith("$") ? color(value.slice(1).replaceAll("-", "_")) : value
  }
  const rows = Array.from({ length: Math.ceil(art.length / 2) }, (_, y) => [art[y * 2]!, art[y * 2 + 1] ?? ""] as const)
  return (
    <box alignItems={SIDES[align]}>
      {rows.map(([upper, lower], y) => (
        <text key={y} wrapMode="none">
          {[...upper].map((key, x) => {
            const [top, bottom] = [of(key), of(lower[x])]
            if (top) return <span key={x} fg={top} bg={bottom}>▀</span>
            return <span key={x} fg={bottom}>{bottom ? "▄" : " "}</span>
          })}
        </text>
      ))}
      <text fg={color("dim")}>v{version}</text>
    </box>
  )
}
