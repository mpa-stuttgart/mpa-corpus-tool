/**
 * A sanitised hast tree (`markdown.renderMarkdown`) as Vue nodes.
 *
 * Drawn as nodes rather than as an HTML string on purpose: nothing a file says
 * ever reaches `innerHTML`, so what is drawn is exactly the elements and
 * attributes the sanitiser let through and not what a browser's HTML parser
 * makes of a string built from them.
 */
import { defineComponent, h, type PropType, type VNode } from "vue";
import type { ElementContent, Root, RootContent } from "hast";

/** hast's property names as the DOM's attribute names. */
function attributes(properties: Record<string, unknown> | undefined): Record<string, unknown> {
    const out: Record<string, unknown> = {};
    for (const [name, value] of Object.entries(properties ?? {})) {
        // `dataImage` is `data-image`; nothing else kept has a capital.
        const attr = name.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`);
        out[attr] = value;
    }
    return out;
}

export function toVNodes(nodes: readonly (RootContent | ElementContent)[]): (VNode | string)[] {
    const out: (VNode | string)[] = [];
    for (const node of nodes) {
        if (node.type === "text") out.push(node.value);
        else if (node.type === "element") {
            out.push(h(node.tagName, attributes(node.properties as Record<string, unknown>),
                       toVNodes(node.children)));
        }
    }
    return out;
}

/** `<HastView :tree="…" />` — the tree, drawn. */
export const HastView = defineComponent({
    name: "PlaintextHastView",
    props: { tree: { type: Object as PropType<Root>, required: true } },
    setup(props) {
        return () => h("div", { class: "mpa-plaintext-md" }, toVNodes(props.tree.children));
    },
});
