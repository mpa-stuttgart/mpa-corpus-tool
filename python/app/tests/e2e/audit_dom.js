/**
 * The DOM audit that runs inside the page (see tests/e2e/ui_audit.py).
 *
 * It answers four questions a screenshot can only hint at, and answers them
 * deterministically:
 *
 *   overflow-viewport  an element sticks out past the window's edge
 *   overflow-clipped   an element sticks out of an ancestor that clips it, so
 *                      part of it is simply not there
 *   overlap            two controls cover each other
 *   unnamed-control    a button/link with no accessible name — nothing a
 *                      screen reader, a tooltip or a hovering user can read
 *   hard-truncation    text is cut off without an ellipsis to say so
 *
 * Returns a flat list of findings; the Python side groups them by route, width
 * and theme. Every finding carries a CSS-ish path so the offending element can
 * be found in the source.
 */
() => {
    const findings = [];
    const vw = document.documentElement.clientWidth;
    const vh = document.documentElement.clientHeight;

    // Overlays legitimately cover the page: a dialog sits on top of the
    // controls it dims, a dropdown over the trigger that opened it. Neither is
    // a layout fault, so both stay out of the overlap comparison.
    const OVERLAY = [
        "[data-radix-popper-content-wrapper]",
        "[role='dialog']",
        "[role='tooltip']",
        "[role='listbox']",
        "[role='menu']",
        "[data-slot='dialog-overlay']",
        "[data-sonner-toaster]",
    ].join(",");

    const inOverlay = (el) => !!el.closest(OVERLAY);

    function visible(el) {
        const st = getComputedStyle(el);
        if (st.display === "none" || st.visibility === "hidden") return false;
        if (parseFloat(st.opacity) === 0) return false;
        if (el.closest("[aria-hidden='true']")) return false;
        const r = el.getBoundingClientRect();
        // Screen-reader-only text (Tailwind's sr-only) is a 1x1 clipped box
        // holding a full sentence. It is deliberately invisible, so it is not a
        // layout element at all — and counting it would report every one of
        // them as truncated text.
        if (r.width < 4 || r.height < 4) return false;
        return true;
    }

    /** Short, readable path — enough to grep the source with. */
    function path(el) {
        const parts = [];
        for (let n = el; n && n.nodeType === 1 && parts.length < 4; n = n.parentElement) {
            let s = n.tagName.toLowerCase();
            if (n.id) { parts.unshift(`${s}#${n.id}`); break; }
            const cls = (n.getAttribute("class") || "")
                .split(/\s+/).filter(Boolean).slice(0, 3).join(".");
            if (cls) s += `.${cls}`;
            parts.unshift(s);
        }
        return parts.join(" > ");
    }

    const label = (el) => {
        const txt = (el.textContent || "").replace(/\s+/g, " ").trim();
        return txt.length > 40 ? `${txt.slice(0, 40)}…` : txt;
    };

    function accessibleName(el) {
        const aria = (el.getAttribute("aria-label") || "").trim();
        if (aria) return aria;
        const by = el.getAttribute("aria-labelledby");
        if (by) {
            const txt = by.split(/\s+/)
                .map((id) => document.getElementById(id)?.textContent || "")
                .join(" ").replace(/\s+/g, " ").trim();
            if (txt) return txt;
        }
        const title = (el.getAttribute("title") || "").trim();
        if (title) return title;
        const own = (el.textContent || "").replace(/\s+/g, " ").trim();
        if (own) return own;
        const img = el.querySelector("img[alt], svg title");
        const alt = img ? (img.getAttribute?.("alt") || img.textContent || "").trim() : "";
        return alt;
    }

    const add = (kind, el, detail, extra = {}) =>
        findings.push({ kind, path: path(el), text: label(el), detail, ...extra });

    // --- 1. Sticking out of the window ------------------------------------
    // Only elements that carry something to see: a wrapper reaching past the
    // edge is normal, a control or a line of text out there is not.
    const meaningful = Array.from(
        document.querySelectorAll(
            "button, a[href], input, select, textarea, [role='button'], " +
            "[role='tab'], [role='combobox'], [role='switch'], " +
            "h1, h2, h3, p, span, label, li, td, th",
        ),
    ).filter((el) => visible(el) && !inOverlay(el));

    for (const el of meaningful) {
        const r = el.getBoundingClientRect();
        // Off to the right or the left of the window. 2px of slack absorbs
        // sub-pixel rounding; anything more is really out there.
        if (r.right > vw + 2 && r.left < vw) {
            add("overflow-viewport", el,
                `sticks out ${Math.round(r.right - vw)} px past the right edge`,
                { overshoot: Math.round(r.right - vw) });
        } else if (r.left < -2 && r.right > 0) {
            add("overflow-viewport", el,
                `sticks out ${Math.round(-r.left)} px past the left edge`,
                { overshoot: Math.round(-r.left) });
        }
    }

    // --- 2. Cut off by an ancestor that clips -----------------------------
    // "Stays in its box" in the literal sense: the nearest ancestor whose
    // overflow is hidden/clip is the box, and a control reaching past it is
    // partly invisible with no way to scroll it into view.
    function clipper(el) {
        for (let n = el.parentElement; n && n !== document.body; n = n.parentElement) {
            const st = getComputedStyle(n);
            const ox = st.overflowX;
            if (ox === "hidden" || ox === "clip") return n;
            if (ox === "auto" || ox === "scroll") return null;   // scrollable: fine
        }
        return null;
    }

    for (const el of meaningful) {
        if (!el.matches("button, a[href], input, select, textarea, [role='button'], [role='combobox']")) {
            continue;   // controls only — prose reflows, a button does not
        }
        const box = clipper(el);
        if (!box) continue;
        const r = el.getBoundingClientRect();
        const b = box.getBoundingClientRect();
        const over = Math.round(Math.max(r.right - b.right, b.left - r.left));
        if (over > 2) {
            add("overflow-clipped", el,
                `sits ${over} px outside ${path(box)} (clipped)`,
                { overshoot: over, container: path(box) });
        }
    }

    // --- 3. Controls covering each other ----------------------------------
    const controls = Array.from(
        document.querySelectorAll(
            "button, a[href], input, select, textarea, [role='button'], " +
            "[role='tab'], [role='combobox'], [role='switch']",
        ),
    ).filter((el) => visible(el) && !inOverlay(el));

    // A control taken out of the flow was PUT where it is: the stepper buttons
    // inside a number field, a clear-button inside a search box. Overlap is
    // their design, so only controls that share the flow are compared — which
    // is exactly where a row that no longer fits does its damage.
    const placed = (el) => {
        const p = getComputedStyle(el).position;
        return p === "absolute" || p === "fixed" || p === "sticky";
    };

    for (let i = 0; i < controls.length; i++) {
        for (let j = i + 1; j < controls.length; j++) {
            const a = controls[i], b = controls[j];
            if (a.contains(b) || b.contains(a)) continue;   // nesting, not overlap
            if (placed(a) || placed(b)) continue;
            const ra = a.getBoundingClientRect(), rb = b.getBoundingClientRect();
            const ox = Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left);
            const oy = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top);
            // 3px in BOTH directions: neighbours sharing a rounded border are
            // not an overlap, a button sitting on another one is.
            if (ox > 3 && oy > 3) {
                findings.push({
                    kind: "overlap",
                    path: path(a),
                    text: label(a),
                    detail: `overlaps ${Math.round(ox)}×${Math.round(oy)} px with ${path(b)}`,
                    other: path(b),
                    otherText: label(b),
                    area: Math.round(ox * oy),
                });
            }
        }
    }

    // --- 4. Controls nobody can read --------------------------------------
    for (const el of controls) {
        if (el.matches("input, textarea, select")) continue;   // labels checked elsewhere
        if (accessibleName(el)) continue;
        add("unnamed-control", el, "button without a label (no text, no aria-label, no title)");
    }

    // --- 5. Text cut off without saying so --------------------------------
    // `truncate` ends in an ellipsis, and that is honest. Hidden overflow with
    // no ellipsis just eats the end of the word.
    const texty = Array.from(document.querySelectorAll("span, p, div, h1, h2, h3, label, td, th, li"))
        .filter((el) => visible(el) && !inOverlay(el) && el.children.length === 0
            && (el.textContent || "").trim().length > 3);
    for (const el of texty) {
        const st = getComputedStyle(el);
        if (st.overflowX !== "hidden" && st.overflowX !== "clip") continue;
        if (st.textOverflow === "ellipsis") continue;
        if (el.scrollWidth > el.clientWidth + 2) {
            add("hard-truncation", el,
                `text ${el.scrollWidth - el.clientWidth} px too wide, without an ellipsis`);
        }
    }

    return { vw, vh, findings };
}
