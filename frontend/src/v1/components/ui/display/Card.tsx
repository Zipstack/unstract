import { cn } from "@v1/lib/cn";
import {
  Children,
  createContext,
  type HTMLAttributes,
  isValidElement,
  type JSX,
  type ReactNode,
  useContext,
  useId,
} from "react";

// The id CardHeader puts on its title, so Card can name its section by it.
const CardTitleId = createContext<string | undefined>(undefined);

export type CardProps = Readonly<HTMLAttributes<HTMLElement>>;

/**
 * A bordered surface holding a CardHeader, CardSections and a CardFooter,
 * with a border between each. With a CardHeader as a direct child it is a
 * `<section>` named by the header's title; without one it is a `<div>`, since
 * an unnamed section is only noise to a screen reader.
 */
export function Card({
  className,
  children,
  ...props
}: CardProps): JSX.Element {
  const titleId = useId();
  const hasHeader = Children.toArray(children).some(
    (child) => isValidElement(child) && child.type === CardHeader,
  );
  const Tag = hasHeader ? "section" : "div";
  return (
    <CardTitleId value={hasHeader ? titleId : undefined}>
      <Tag
        data-slot="card"
        aria-labelledby={hasHeader ? titleId : undefined}
        className={cn(
          "ui:flex ui:min-w-0 ui:flex-col ui:divide-y ui:divide-border ui:rounded-md ui:border ui:border-border ui:bg-card ui:text-card-foreground",
          className,
        )}
        {...props}
      >
        {children}
      </Tag>
    </CardTitleId>
  );
}

export type CardHeaderProps = Readonly<{
  title: ReactNode;
  description?: ReactNode;
  /** Buttons or a badge, placed at the end of the header. */
  actions?: ReactNode;
  /** Heading level of the title, to fit the page outline. Default 3. */
  level?: 2 | 3 | 4;
  className?: string;
}>;

export function CardHeader({
  title,
  description,
  actions,
  level = 3,
  className,
}: CardHeaderProps): JSX.Element {
  const titleId = useContext(CardTitleId);
  const Heading = `h${level}` as const;
  return (
    <div
      data-slot="card-header"
      className={cn(
        "ui:flex ui:items-start ui:justify-between ui:gap-3 ui:p-3",
        className,
      )}
    >
      <div className="ui:flex ui:min-w-0 ui:flex-col">
        <Heading
          id={titleId}
          className="ui:m-0 ui:text-body ui:font-semibold ui:wrap-break-word"
        >
          {title}
        </Heading>
        {description ? (
          <p className="ui:m-0 ui:text-caption ui:text-muted-foreground">
            {description}
          </p>
        ) : null}
      </div>
      {actions ? (
        <div className="ui:flex ui:shrink-0 ui:items-center ui:gap-2">
          {actions}
        </div>
      ) : null}
    </div>
  );
}

export type CardSectionProps = Readonly<HTMLAttributes<HTMLDivElement>>;

export function CardSection({
  className,
  ...props
}: CardSectionProps): JSX.Element {
  return (
    <div
      data-slot="card-section"
      className={cn("ui:min-w-0 ui:p-3", className)}
      {...props}
    />
  );
}

export type CardFooterProps = Readonly<HTMLAttributes<HTMLDivElement>>;

export function CardFooter({
  className,
  ...props
}: CardFooterProps): JSX.Element {
  return (
    <div
      data-slot="card-footer"
      className={cn(
        "ui:flex ui:items-center ui:justify-between ui:gap-2 ui:px-3 ui:py-2.5 ui:text-caption ui:text-muted-foreground",
        className,
      )}
      {...props}
    />
  );
}
