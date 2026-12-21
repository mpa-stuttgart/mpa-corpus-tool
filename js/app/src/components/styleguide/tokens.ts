/**
 * The house token catalogue: every custom property `index.css` declares, with
 * the utility it is normally reached through and the sentence that decides
 * between two candidates.
 *
 * This file is the styleguide's content AND the subject of `tokens.test.ts`,
 * which compares it against `index.css` in both directions. A new token without
 * a catalogue entry fails the test, and so does an entry for a token that no
 * longer exists — which is what keeps the page from drifting into fiction.
 *
 * The data stays here; the prose lives in the i18n catalogues under
 * `styleguide.groups` and `styleguide.tokens`, in both languages, and is
 * resolved with `t()` where it is rendered. `tokens.test.ts` checks that every
 * key named here exists in both catalogues and that no token prose is left
 * without an entry.
 */

export interface TokenSpec {
    /** Custom-property name exactly as declared in `index.css`. */
    name: string;
    /** How the token is normally reached — utility class or `var()`. */
    utility: string;
    /** Message key of what it is for (`styleguide.tokens.*`). */
    useKey: string;
}

export interface TokenGroup {
    id: string;
    /** Message key of the chapter title (`styleguide.groups.<id>.title`). */
    titleKey: string;
    /** Message key of the chapter lead (`styleguide.groups.<id>.lead`). */
    leadKey: string;
    tokens: TokenSpec[];
}

export const COLOR_GROUPS: TokenGroup[] = [
    {
        id: "ground",
        titleKey: "styleguide.groups.ground.title",
        leadKey: "styleguide.groups.ground.lead",
        tokens: [
            {
                name: "--background",
                utility: "bg-background",
                useKey: "styleguide.tokens.background",
            },
            {
                name: "--foreground",
                utility: "text-foreground",
                useKey: "styleguide.tokens.foreground",
            },
            {
                name: "--card",
                utility: "bg-card",
                useKey: "styleguide.tokens.card",
            },
            {
                name: "--card-foreground",
                utility: "text-card-foreground",
                useKey: "styleguide.tokens.cardForeground",
            },
            {
                name: "--popover",
                utility: "bg-popover",
                useKey: "styleguide.tokens.popover",
            },
            {
                name: "--popover-foreground",
                utility: "text-popover-foreground",
                useKey: "styleguide.tokens.popoverForeground",
            },
        ],
    },
    {
        id: "shell",
        titleKey: "styleguide.groups.shell.title",
        leadKey: "styleguide.groups.shell.lead",
        tokens: [
            {
                name: "--desk",
                utility: "bg-desk",
                useKey: "styleguide.tokens.desk",
            },
            {
                name: "--sheet-edge",
                utility: "sheet",
                useKey: "styleguide.tokens.sheetEdge",
            },
            {
                name: "--sheet-shadow",
                utility: "sheet",
                useKey: "styleguide.tokens.sheetShadow",
            },
            {
                name: "--panel-header",
                utility: "bg-panel-header",
                useKey: "styleguide.tokens.panelHeader",
            },
            {
                name: "--seam",
                utility: "border-seam",
                useKey: "styleguide.tokens.seam",
            },
            {
                name: "--pipeline-edge",
                utility: "var(--pipeline-edge)",
                useKey: "styleguide.tokens.pipelineEdge",
            },
            {
                name: "--sidebar",
                utility: "bg-sidebar",
                useKey: "styleguide.tokens.sidebar",
            },
            {
                name: "--sidebar-foreground",
                utility: "text-sidebar-foreground",
                useKey: "styleguide.tokens.sidebarForeground",
            },
            {
                name: "--sidebar-primary",
                utility: "bg-sidebar-primary",
                useKey: "styleguide.tokens.sidebarPrimary",
            },
            {
                name: "--sidebar-primary-foreground",
                utility: "text-sidebar-primary-foreground",
                useKey: "styleguide.tokens.sidebarPrimaryForeground",
            },
            {
                name: "--sidebar-accent",
                utility: "bg-sidebar-accent",
                useKey: "styleguide.tokens.sidebarAccent",
            },
            {
                name: "--sidebar-accent-foreground",
                utility: "text-sidebar-accent-foreground",
                useKey: "styleguide.tokens.sidebarAccentForeground",
            },
            {
                name: "--sidebar-border",
                utility: "border-sidebar-border",
                useKey: "styleguide.tokens.sidebarBorder",
            },
            {
                name: "--sidebar-ring",
                utility: "ring-sidebar-ring",
                useKey: "styleguide.tokens.sidebarRing",
            },
        ],
    },
    {
        id: "action",
        titleKey: "styleguide.groups.action.title",
        leadKey: "styleguide.groups.action.lead",
        tokens: [
            {
                name: "--primary",
                utility: "bg-primary",
                useKey: "styleguide.tokens.primary",
            },
            {
                name: "--primary-foreground",
                utility: "text-primary-foreground",
                useKey: "styleguide.tokens.primaryForeground",
            },
            {
                name: "--secondary",
                utility: "bg-secondary",
                useKey: "styleguide.tokens.secondary",
            },
            {
                name: "--secondary-foreground",
                utility: "text-secondary-foreground",
                useKey: "styleguide.tokens.secondaryForeground",
            },
            {
                name: "--accent",
                utility: "bg-accent",
                useKey: "styleguide.tokens.accent",
            },
            {
                name: "--accent-foreground",
                utility: "text-accent-foreground",
                useKey: "styleguide.tokens.accentForeground",
            },
            {
                name: "--muted",
                utility: "bg-muted",
                useKey: "styleguide.tokens.muted",
            },
            {
                name: "--muted-foreground",
                utility: "text-muted-foreground",
                useKey: "styleguide.tokens.mutedForeground",
            },
        ],
    },
    {
        id: "line",
        titleKey: "styleguide.groups.line.title",
        leadKey: "styleguide.groups.line.lead",
        tokens: [
            {
                name: "--border",
                utility: "border",
                useKey: "styleguide.tokens.border",
            },
            {
                name: "--input",
                utility: "border-input",
                useKey: "styleguide.tokens.input",
            },
            {
                name: "--ring",
                utility: "ring-ring",
                useKey: "styleguide.tokens.ring",
            },
        ],
    },
    {
        id: "signal",
        titleKey: "styleguide.groups.signal.title",
        leadKey: "styleguide.groups.signal.lead",
        tokens: [
            {
                name: "--destructive",
                utility: "bg-destructive / text-destructive",
                useKey: "styleguide.tokens.destructive",
            },
            {
                name: "--destructive-foreground",
                utility: "text-destructive-foreground",
                useKey: "styleguide.tokens.destructiveForeground",
            },
            {
                name: "--house-in",
                utility: "text-house-in / bg-house-in/10",
                useKey: "styleguide.tokens.houseIn",
            },
            {
                name: "--accent-blue",
                utility: "bg-accent-blue / border-accent-blue",
                useKey: "styleguide.tokens.accentBlue",
            },
            {
                name: "--accent-blue-ink",
                utility: "text-accent-blue-ink",
                useKey: "styleguide.tokens.accentBlueInk",
            },
            {
                name: "--accent-amber",
                utility: "bg-accent-amber / border-accent-amber",
                useKey: "styleguide.tokens.accentAmber",
            },
            {
                name: "--accent-amber-ink",
                utility: "text-accent-amber-ink",
                useKey: "styleguide.tokens.accentAmberInk",
            },
        ],
    },
    {
        id: "chart",
        titleKey: "styleguide.groups.chart.title",
        leadKey: "styleguide.groups.chart.lead",
        tokens: [
            { name: "--chart-1", utility: "bg-chart-1", useKey: "styleguide.tokens.chart1" },
            { name: "--chart-2", utility: "bg-chart-2", useKey: "styleguide.tokens.chart2" },
            { name: "--chart-3", utility: "bg-chart-3", useKey: "styleguide.tokens.chart3" },
            { name: "--chart-4", utility: "bg-chart-4", useKey: "styleguide.tokens.chart4" },
            { name: "--chart-5", utility: "bg-chart-5", useKey: "styleguide.tokens.chart5" },
        ],
    },
];

/**
 * Tokens that are measurements rather than colours. They have no dark-mode
 * counterpart, which is why `theme.test.ts` exempts them from its parity check.
 */
export const SIZE_TOKENS: TokenSpec[] = [
    {
        name: "--radius",
        utility: "rounded-lg",
        useKey: "styleguide.tokens.radius",
    },
];

/** Every token the catalogue documents — what `tokens.test.ts` checks. */
export const ALL_TOKENS: TokenSpec[] = [
    ...COLOR_GROUPS.flatMap((g) => g.tokens),
    ...SIZE_TOKENS,
];
