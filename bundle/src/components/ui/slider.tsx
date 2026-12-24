import { useLayoutEffect, useRef, useState } from "react"
import { Slider as SliderPrimitive } from "@base-ui/react/slider"
import { cn } from "cn"

function Slider({
  className,
  defaultValue,
  value,
  min = 0,
  max = 100,
  ...props
}: SliderPrimitive.Root.Props) {
  // One thumb for a number, and one for each of a list.
  const shown = value ?? defaultValue
  const thumbs = Array.isArray(shown) ? shown.length : 1
  // The primitive hides a thumb until it has measured where it goes. It
  // measures as the thumb is made and when the value changes, so one made
  // where nothing shows, in a tab that is not open, would stay hidden. The
  // thumbs are made anew when the slider comes to have a width.
  const root = useRef<HTMLDivElement>(null)
  const [shows, setShows] = useState(0)
  useLayoutEffect(() => {
    const el = root.current
    if (!el || el.getBoundingClientRect().width > 0) return
    const seen = new ResizeObserver(() => {
      if (el.getBoundingClientRect().width === 0) return
      seen.disconnect()
      setShows(1)
    })
    seen.observe(el)
    return () => seen.disconnect()
  }, [])

  return (
    <SliderPrimitive.Root
      ref={root}
      className={cn("data-horizontal:w-full data-vertical:h-full", className)}
      data-slot="slider"
      data-press=""
      defaultValue={defaultValue}
      value={value}
      min={min}
      max={max}
      thumbAlignment="edge"
      {...props}
    >
      <SliderPrimitive.Control className="relative flex w-full touch-none items-center select-none data-disabled:opacity-50 data-vertical:h-full data-vertical:min-h-40 data-vertical:w-auto data-vertical:flex-col">
        <SliderPrimitive.Track
          data-slot="slider-track"
          className="relative grow overflow-hidden rounded-full bg-muted select-none data-horizontal:h-1 data-horizontal:w-full data-vertical:h-full data-vertical:w-1"
        >
          <SliderPrimitive.Indicator
            data-slot="slider-range"
            className="bg-primary select-none data-horizontal:h-full data-vertical:w-full"
          />
        </SliderPrimitive.Track>
        {Array.from({ length: thumbs }, (_, index) => (
          <SliderPrimitive.Thumb
            data-slot="slider-thumb"
            key={`${shows}-${index}`}
            className="relative block size-3 shrink-0 rounded-full border border-ring bg-white ring-ring/50 transition-[color,box-shadow] select-none after:absolute after:-inset-2 hover:ring-3 focus-visible:ring-3 focus-visible:outline-hidden active:ring-3 disabled:pointer-events-none disabled:opacity-50"
          />
        ))}
      </SliderPrimitive.Control>
    </SliderPrimitive.Root>
  )
}

export { Slider }
