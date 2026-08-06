import { cn } from "@/lib/utils"
import { Loader2Icon } from "lucide-react"

const TSHIRT_SIZE_CLASS: Record<string, string> = {
  xs: "size-3",
  sm: "size-3.5",
  md: "size-4",
  lg: "size-5",
  xl: "size-6",
}

function Spinner({
  className,
  size,
  ...props
}: Omit<React.ComponentProps<"svg">, "size"> & { size?: number | string }) {
  const sizeClass =
    typeof size === "string" && size in TSHIRT_SIZE_CLASS
      ? TSHIRT_SIZE_CLASS[size]
      : "size-4"
  const numericSize = typeof size === "number" ? size : undefined
  return (
    <Loader2Icon
      role="status"
      aria-label="Loading"
      className={cn(sizeClass, "animate-spin", className)}
      size={numericSize}
      {...props}
    />
  )
}

export { Spinner }
