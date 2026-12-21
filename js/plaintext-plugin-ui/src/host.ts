/**
 * The host, reachable from anywhere in the viewer's tree.
 *
 * `register(host)` is called once, outside any component, so the object has to
 * travel somehow. Provide/inject rather than a module-level variable: a
 * deployment may register this plugin twice under different ids (a second
 * text service, a staging one), and a module-level host would silently be the
 * last one to register for both trees.
 */
import { inject, type InjectionKey } from "vue";
import type { PluginHost } from "@mpa/plugin-sdk";

export const HOST_KEY: InjectionKey<PluginHost> = Symbol("mpa-plaintext-plugin-host");

export function usePluginHost(): PluginHost {
    const host = inject(HOST_KEY);
    if (!host) throw new Error("text viewer rendered outside its plugin root");
    return host;
}
