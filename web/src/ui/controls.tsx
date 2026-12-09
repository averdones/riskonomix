import {
  type ButtonHTMLAttributes,
  type ReactNode,
  forwardRef,
  useEffect,
  useId,
  useState,
} from "react";
import {
  DropdownMenu,
  Slider as RadixSlider,
  Switch as RadixSwitch,
  ToggleGroup,
  Tooltip as RadixTooltip,
} from "radix-ui";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  CircleDashed,
  Copy,
  Info,
  Loader2,
  Minus,
  MoreHorizontal,
  Plus,
  XCircle,
  type LucideIcon,
} from "lucide-react";
import { humanize } from "../lib/format";

type Variant = "primary" | "secondary" | "ghost" | "danger";

export const Button = forwardRef<
  HTMLButtonElement,
  ButtonHTMLAttributes<HTMLButtonElement> & {
    variant?: Variant;
    size?: "sm" | "md" | "lg";
    icon?: LucideIcon;
    trailingIcon?: LucideIcon;
    loading?: boolean;
  }
>(function Button(
  {
    variant = "secondary",
    size = "md",
    icon: LeadingIcon,
    trailingIcon: TrailingIcon,
    loading,
    className = "",
    children,
    type = "button",
    ...props
  },
  ref,
) {
  const Lead = loading ? Loader2 : LeadingIcon;
  return (
    <button
      ref={ref}
      type={type}
      className={`btn btn-${variant} btn-${size} ${className}`}
      {...props}
    >
      {Lead && (
        <Lead size={size === "sm" ? 14 : 16} className={loading ? "spin" : ""} />
      )}
      {children}
      {TrailingIcon && <TrailingIcon size={size === "sm" ? 14 : 16} />}
    </button>
  );
});

/** Link styled as a button, for downloads and navigation. */
export function LinkButton({
  href,
  variant = "secondary",
  size = "md",
  icon: Icon,
  children,
  ...props
}: {
  href: string;
  variant?: Variant;
  size?: "sm" | "md" | "lg";
  icon?: LucideIcon;
  children: ReactNode;
  target?: string;
  rel?: string;
  download?: boolean;
}) {
  return (
    <a href={href} className={`btn btn-${variant} btn-${size}`} {...props}>
      {Icon && <Icon size={size === "sm" ? 14 : 16} />}
      {children}
    </a>
  );
}

export function TooltipProvider({ children }: { children: ReactNode }) {
  return (
    <RadixTooltip.Provider delayDuration={350} skipDelayDuration={150}>
      {children}
    </RadixTooltip.Provider>
  );
}

export function Tooltip({
  content,
  children,
  side = "bottom",
}: {
  content: ReactNode;
  children: ReactNode;
  side?: "top" | "bottom" | "left" | "right";
}) {
  return (
    <RadixTooltip.Root>
      <RadixTooltip.Trigger asChild>{children}</RadixTooltip.Trigger>
      <RadixTooltip.Portal>
        <RadixTooltip.Content className="tooltip" side={side} sideOffset={6}>
          {content}
        </RadixTooltip.Content>
      </RadixTooltip.Portal>
    </RadixTooltip.Root>
  );
}

export const IconButton = forwardRef<
  HTMLButtonElement,
  ButtonHTMLAttributes<HTMLButtonElement> & {
    icon: LucideIcon;
    label: string;
    size?: number;
    tooltip?: boolean;
  }
>(function IconButton(
  { icon: Icon, label, size = 18, tooltip = true, className = "", ...props },
  ref,
) {
  const button = (
    <button
      ref={ref}
      type="button"
      aria-label={label}
      className={`icon-btn ${className}`}
      {...props}
    >
      <Icon size={size} />
    </button>
  );
  return tooltip ? <Tooltip content={label}>{button}</Tooltip> : button;
});

export function Field({
  label,
  hint,
  children,
  aside,
  htmlFor,
}: {
  label: ReactNode;
  hint?: ReactNode;
  children: ReactNode;
  aside?: ReactNode;
  htmlFor?: string;
}) {
  const content = (
    <>
      <span className="field-label">
        <span>{label}</span>
        {aside}
      </span>
      {children}
      {hint && <small className="field-hint">{hint}</small>}
    </>
  );
  return htmlFor ? (
    <div className="field">
      <label className="field-label" htmlFor={htmlFor}>
        {label}
        {aside}
      </label>
      {children}
      {hint && <small className="field-hint">{hint}</small>}
    </div>
  ) : (
    <label className="field">{content}</label>
  );
}

export function Segmented<T extends string>({
  value,
  options,
  onChange,
  label,
  size = "md",
  full = false,
}: {
  value: T;
  options: { value: T; label: ReactNode; title?: string }[];
  onChange: (value: T) => void;
  label: string;
  size?: "sm" | "md";
  full?: boolean;
}) {
  return (
    <ToggleGroup.Root
      type="single"
      className={`segmented segmented-${size} ${full ? "segmented-full" : ""}`}
      value={value}
      aria-label={label}
      onValueChange={(v) => v && onChange(v as T)}
    >
      {options.map((o) => (
        <ToggleGroup.Item
          key={o.value}
          value={o.value}
          title={o.title}
          className="segmented-item"
        >
          {o.label}
        </ToggleGroup.Item>
      ))}
    </ToggleGroup.Root>
  );
}

export function Switch({
  checked,
  onChange,
  label,
  disabled,
}: {
  checked: boolean;
  onChange: (value: boolean) => void;
  label: string;
  disabled?: boolean;
}) {
  return (
    <RadixSwitch.Root
      className="switch"
      checked={checked}
      onCheckedChange={onChange}
      aria-label={label}
      disabled={disabled}
    >
      <RadixSwitch.Thumb className="switch-thumb" />
    </RadixSwitch.Root>
  );
}

/** A labelled row with a description and a switch on the right. */
export function SwitchRow({
  title,
  description,
  checked,
  onChange,
  label,
  warning,
  children,
}: {
  title: ReactNode;
  description?: ReactNode;
  checked: boolean;
  onChange: (value: boolean) => void;
  label: string;
  warning?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <div className="switch-row">
      <div className="switch-row-text">
        <strong>{title}</strong>
        {description && <p>{description}</p>}
        {checked && warning && (
          <Callout tone="warning" compact>
            {warning}
          </Callout>
        )}
        {children}
      </div>
      <Switch checked={checked} onChange={onChange} label={label} />
    </div>
  );
}

const round = (value: number, digits = 6) =>
  Math.round(value * 10 ** digits) / 10 ** digits;

export function Slider({
  value,
  onChange,
  min,
  max,
  step,
  label,
}: {
  value: number;
  onChange: (value: number) => void;
  min: number;
  max: number;
  step: number;
  label: string;
}) {
  return (
    <RadixSlider.Root
      className="slider"
      min={min}
      max={max}
      step={step}
      value={[Math.min(max, Math.max(min, value))]}
      onValueChange={([v]) => onChange(round(v))}
    >
      <RadixSlider.Track className="slider-track">
        <RadixSlider.Range className="slider-range" />
      </RadixSlider.Track>
      <RadixSlider.Thumb className="slider-thumb" aria-label={label} />
    </RadixSlider.Root>
  );
}

export function RangeSlider({
  value,
  onChange,
  min,
  max,
  step,
  labels,
  minSteps = 1,
  className = "",
  children,
}: {
  value: [number, number];
  onChange: (value: [number, number]) => void;
  min: number;
  max: number;
  step: number;
  labels: [string, string];
  minSteps?: number;
  className?: string;
  children?: ReactNode;
}) {
  const clamp = (v: number) => Math.min(max, Math.max(min, v));
  return (
    <RadixSlider.Root
      className={`slider ${className}`}
      min={min}
      max={max}
      step={step}
      minStepsBetweenThumbs={minSteps}
      value={[clamp(value[0]), clamp(value[1])]}
      onValueChange={([a, b]) => onChange([round(a), round(b)])}
    >
      <RadixSlider.Track className="slider-track">
        {children}
        <RadixSlider.Range className="slider-range" />
      </RadixSlider.Track>
      <RadixSlider.Thumb className="slider-thumb" aria-label={labels[0]} />
      <RadixSlider.Thumb className="slider-thumb" aria-label={labels[1]} />
    </RadixSlider.Root>
  );
}

/**
 * Numeric input that keeps a local text buffer, so partially typed values
 * ("0.", "-") are not lost, and that can edit fractions as percentages.
 */
export function NumberField({
  value,
  onChange,
  unit,
  percent = false,
  step = "any",
  min,
  max,
  id,
  label,
  integer = false,
  nullable = false,
  className = "",
}: {
  value: number | null | undefined;
  onChange: (value: number | null) => void;
  unit?: string;
  percent?: boolean;
  step?: number | "any";
  min?: number;
  max?: number;
  id?: string;
  label?: string;
  integer?: boolean;
  nullable?: boolean;
  className?: string;
}) {
  const shown = (v: number | null | undefined) =>
    v == null || !Number.isFinite(v) ? "" : String(percent ? round(v * 100, 8) : v);
  const [text, setText] = useState(shown(value));
  const [focused, setFocused] = useState(false);
  useEffect(() => {
    if (!focused) setText(shown(value));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value, focused, percent]);
  return (
    <div className={`number-field ${unit ? "has-unit" : ""} ${className}`}>
      <input
        id={id}
        aria-label={label}
        type="text"
        inputMode={integer ? "numeric" : "decimal"}
        value={text}
        data-step={step}
        data-min={min}
        data-max={max}
        onFocus={() => setFocused(true)}
        onBlur={() => {
          setFocused(false);
          setText(shown(value));
        }}
        onChange={(e) => {
          const raw = e.target.value.replace(",", ".");
          setText(e.target.value);
          if (raw.trim() === "") {
            if (nullable) onChange(null);
            return;
          }
          const n = Number(raw);
          if (!Number.isFinite(n)) return;
          onChange(percent ? round(n / 100, 10) : n);
        }}
      />
      {unit && <span className="number-unit">{unit}</span>}
    </div>
  );
}

/** Compact − value + control for values on a fixed grid. */
export function Stepper({
  value,
  onChange,
  step,
  min = 0,
  max = Infinity,
  unit,
  label,
}: {
  value: number;
  onChange: (value: number) => void;
  step: number;
  min?: number;
  max?: number;
  unit?: string;
  label: string;
}) {
  const id = useId();
  return (
    <div className="stepper" role="group" aria-labelledby={id}>
      <span id={id} className="visually-hidden">
        {label}
      </span>
      <button
        type="button"
        aria-label={`Decrease ${label}`}
        disabled={value - step < min - 1e-9}
        onClick={() => onChange(round(Math.max(min, value - step)))}
      >
        <Minus size={14} />
      </button>
      <NumberField
        value={value}
        label={label}
        onChange={(v) => v != null && onChange(v)}
        unit={unit}
      />
      <button
        type="button"
        aria-label={`Increase ${label}`}
        disabled={value + step > max + 1e-9}
        onClick={() => onChange(round(Math.min(max, value + step)))}
      >
        <Plus size={14} />
      </button>
    </div>
  );
}

export function Badge({
  children,
  tone = "neutral",
}: {
  children: ReactNode;
  tone?: "neutral" | "accent" | "success" | "warning" | "danger" | "info";
}) {
  return <span className={`badge badge-${tone}`}>{children}</span>;
}

const STATUS: Record<
  string,
  { tone: "neutral" | "success" | "warning" | "danger" | "info"; icon: LucideIcon }
> = {
  completed: { tone: "success", icon: CheckCircle2 },
  complete: { tone: "success", icon: CheckCircle2 },
  running: { tone: "info", icon: Loader2 },
  cancelling: { tone: "warning", icon: Loader2 },
  failed: { tone: "danger", icon: XCircle },
  interrupted: { tone: "warning", icon: AlertTriangle },
  cancelled: { tone: "neutral", icon: CircleDashed },
  not_requested: { tone: "neutral", icon: CircleDashed },
};

export function StatusPill({ status }: { status: string }) {
  const { tone, icon: Icon } = STATUS[status] ?? {
    tone: "neutral",
    icon: CircleDashed,
  };
  const spinning = status === "running" || status === "cancelling";
  return (
    <span className={`status-pill status-${tone}`}>
      <Icon size={13} className={spinning ? "spin" : ""} aria-hidden />
      {humanize(status)}
    </span>
  );
}

const CALLOUT_ICON = {
  info: Info,
  warning: AlertTriangle,
  danger: XCircle,
  success: CheckCircle2,
};

export function Callout({
  tone = "info",
  title,
  children,
  compact = false,
  action,
}: {
  tone?: "info" | "warning" | "danger" | "success";
  title?: ReactNode;
  children?: ReactNode;
  compact?: boolean;
  action?: ReactNode;
}) {
  const Icon = CALLOUT_ICON[tone];
  return (
    <div
      className={`callout callout-${tone} ${compact ? "callout-compact" : ""}`}
      role={tone === "danger" ? "alert" : undefined}
    >
      <Icon size={compact ? 14 : 16} aria-hidden />
      <div className="callout-body">
        {title && <strong>{title}</strong>}
        {children && <div>{children}</div>}
      </div>
      {action}
    </div>
  );
}

export function ErrorNote({
  message,
  onDismiss,
}: {
  message: string | null | undefined;
  onDismiss?: () => void;
}) {
  if (!message) return null;
  return (
    <Callout
      tone="danger"
      action={
        onDismiss && (
          <button className="callout-dismiss" onClick={onDismiss}>
            Dismiss
          </button>
        )
      }
    >
      <span className="pre-line">{message}</span>
    </Callout>
  );
}

export function EmptyState({
  icon: Icon,
  title,
  children,
  action,
}: {
  icon: LucideIcon;
  title: string;
  children?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="empty-state">
      <div className="empty-icon">
        <Icon size={22} />
      </div>
      <h2>{title}</h2>
      {children && <p>{children}</p>}
      {action}
    </div>
  );
}

export function CopyButton({ text, label = "Copy" }: { text: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <Button
      size="sm"
      variant="ghost"
      icon={copied ? Check : Copy}
      onClick={() => {
        void navigator.clipboard?.writeText(text).then(() => {
          setCopied(true);
          setTimeout(() => setCopied(false), 1600);
        });
      }}
    >
      {copied ? "Copied" : label}
    </Button>
  );
}

export function Swatch({ color, size = 10 }: { color: string; size?: number }) {
  return (
    <span
      className="swatch"
      style={{ background: color, width: size, height: size }}
      aria-hidden
    />
  );
}

export type MenuItem =
  | {
      label: string;
      icon?: LucideIcon;
      onSelect?: () => void;
      href?: string;
      danger?: boolean;
      disabled?: boolean;
    }
  | "separator";

export function Menu({
  items,
  label,
  trigger,
  align = "end",
}: {
  items: MenuItem[];
  label: string;
  trigger?: ReactNode;
  align?: "start" | "end";
}) {
  return (
    <DropdownMenu.Root modal={false}>
      <DropdownMenu.Trigger asChild>
        {trigger ?? (
          <button type="button" className="icon-btn" aria-label={label}>
            <MoreHorizontal size={18} />
          </button>
        )}
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content className="menu" align={align} sideOffset={6}>
          {items.map((item, i) =>
            item === "separator" ? (
              <DropdownMenu.Separator key={i} className="menu-separator" />
            ) : (
              <DropdownMenu.Item
                key={item.label}
                className={`menu-item ${item.danger ? "menu-danger" : ""}`}
                disabled={item.disabled}
                onSelect={item.onSelect}
                asChild={Boolean(item.href)}
              >
                {item.href ? (
                  <a href={item.href}>
                    {item.icon && <item.icon size={15} />}
                    {item.label}
                  </a>
                ) : (
                  <>
                    {item.icon && <item.icon size={15} />}
                    {item.label}
                  </>
                )}
              </DropdownMenu.Item>
            ),
          )}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}
