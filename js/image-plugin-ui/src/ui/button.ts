import { cva, type VariantProps } from "class-variance-authority";

/**
 * A button that looks like the host's.
 *
 * The variants are a narrow copy of the application's own (`ui/button`), which
 * a plugin cannot import: `@mpa/app` is a private workspace, and a third party
 * has no more access to it than to the host's database. What a plugin CAN
 * share is everything underneath — the token names, Tailwind, cva — and that
 * is enough for a control that is indistinguishable from a first-party one in
 * both themes.
 *
 * Kept to the two variants this viewer uses. A plugin's design system is not a
 * goal; not looking bolted on is.
 */
export const buttonVariants = cva(
    "inline-flex shrink-0 items-center justify-center gap-1.5 whitespace-nowrap"
    + " rounded-md text-xs font-medium outline-none transition-colors"
    + " focus-visible:ring-2 focus-visible:ring-ring"
    + " disabled:pointer-events-none disabled:opacity-50"
    + " [&_svg]:pointer-events-none [&_svg]:shrink-0",
    {
        variants: {
            variant: {
                ghost: "hover:bg-accent hover:text-accent-foreground",
                outline: "border border-border bg-background hover:bg-accent"
                    + " hover:text-accent-foreground",
            },
            size: {
                sm: "h-7 px-2",
                icon: "size-7",
            },
        },
        defaultVariants: { variant: "ghost", size: "sm" },
    },
);

export type ButtonVariants = VariantProps<typeof buttonVariants>;
