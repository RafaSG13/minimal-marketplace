/** The browser of /agents: the agents at the left, and everything about the selected one at the right. */
import type { ScrollBoxRenderable } from "@opentui/core"
import { type Drawn, isKey, useColors, useKeys } from "minimal/ui"
import { useRef } from "react"

type Row = { id: string; indent: string; glyph: string; style: string; label: string; details: string }
type Props = { rows: Row[]; selected: string | null; detail: string; cancelKey: string; closeKey: string }

/** Columns under which the details go below the list. */
const WIDE = 90

export function Agents({ rows, selected, detail, cancelKey, closeKey, width, height = 20, send, close }: Drawn<Props>) {
  const color = useColors()
  const details = useRef<ScrollBoxRenderable>(null)
  const at = rows.findIndex((row) => row.id === selected)
  const select = (index: number) => {
    const row = rows[Math.max(0, Math.min(rows.length - 1, index))]
    if (!row) return
    details.current?.scrollTo(0)
    send({ select: row.id })
  }
  useKeys((key) => {
    if (isKey(key, "up")) select(at - 1)
    else if (isKey(key, "down")) select(at + 1)
    else if (isKey(key, "pageup")) details.current?.scrollBy(-5)
    else if (isKey(key, "pagedown")) details.current?.scrollBy(5)
    else if (isKey(key, cancelKey)) send({ cancel: selected })
    else if (isKey(key, closeKey)) close()
    else return false
    return true
  })
  const wide = width >= WIDE
  const fits = Math.max(1, (wide ? height : Math.floor(height / 2)) - 2)
  const first = Math.max(0, Math.min(at - Math.floor(fits / 2), rows.length - fits))
  return (
    <box height={height}>
      <box flexGrow={1} flexBasis={0} flexDirection={wide ? "row" : "column"} columnGap={2}>
        <box width={wide ? "45%" : undefined} flexShrink={0}>
          {rows.slice(first, first + fits).map((row) => {
            const on = row.id === selected
            return (
              <text key={row.id} wrapMode="none" truncate bg={on ? color("panel") : undefined} onMouseDown={() => send({ select: row.id })}>
                <span fg={color("accent")}>{on ? "▸ " : "  "}</span>{row.indent}<span fg={color(row.style)}>{row.glyph}</span>{" "}
                <span fg={color(on ? "accent" : "foreground")}>{row.label}</span><span fg={color("dim")}>{`  ${row.details}`}</span>
              </text>
            )
          })}
        </box>
        <scrollbox ref={details} flexGrow={1} flexBasis={0} focusable={false} border={[wide ? "left" : "top"]} borderColor={color("border")} contentOptions={{ paddingLeft: 1 }}>
          <text fg={color("foreground")}>{detail}</text>
        </scrollbox>
      </box>
      <text fg={color("dim")} wrapMode="none">{`↑↓ select · pgup pgdn scroll · ${cancelKey} interrupts a running agent · ${closeKey} or esc closes`}</text>
    </box>
  )
}
