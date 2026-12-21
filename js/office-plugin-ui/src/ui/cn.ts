import { clsx, type ClassValue } from "clsx";

/**
 * Class names, conditions folded in — the host's `@/lib/utils` minus one line.
 *
 * The host's version also runs `tailwind-merge`, so that a caller's class beats
 * a component's default rather than both landing in the attribute and the
 * cascade deciding. That is worth it in an application; in a runtime-loaded
 * plugin bundle it is 90 kB of vendored rules for a component nobody passes
 * classes to from outside this package. Add it when your surface takes classes
 * from its callers — it is on npm, like clsx, and the host's internals are not
 * a plugin's dependency either way.
 */
export function cn(...inputs: ClassValue[]) {
    return clsx(inputs);
}
