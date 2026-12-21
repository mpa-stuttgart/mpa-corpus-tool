/**
 * Files out of a paste — a screenshot, a picture copied from a page, a file
 * copied in the file manager.
 *
 * The server decides by the NAME what a file is (`/api/agent/attachment` reads
 * the extension), and a clipboard picture has none worth keeping: browsers
 * call every one of them `image.png`, or nothing at all. So a picture without
 * a name of its own is named here — after what it is and when it was pasted,
 * with the extension its type says — and two screenshots in one chat are two
 * files rather than `image.png` and `image (2).png`.
 */

/** What a browser calls a clipboard picture that had no name. */
const GENERIC_NAME = /^image\.[a-z0-9]+$/i;

const EXTENSIONS: Record<string, string> = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/bmp": "bmp",
};

function stamp(at: Date): string {
    const two = (n: number) => String(n).padStart(2, "0");
    return `${at.getFullYear()}-${two(at.getMonth() + 1)}-${two(at.getDate())}`
        + ` ${two(at.getHours())}.${two(at.getMinutes())}.${two(at.getSeconds())}`;
}

/**
 * Every file in the clipboard, a nameless picture named `<base> <stamp>.<ext>`.
 * Empty when the paste carries none — then it is text, and stays the
 * textarea's.
 */
export function pastedFiles(data: DataTransfer | null | undefined, base: string,
                            at: Date = new Date()): File[] {
    const files = Array.from(data?.items ?? [])
        .filter((item) => item.kind === "file")
        .map((item) => item.getAsFile())
        .filter((file): file is File => !!file);
    return files.map((file, i) => {
        const named = file.name && !GENERIC_NAME.test(file.name)
            && file.name.includes(".");
        const ext = EXTENSIONS[file.type];
        if (named || !ext) return file;
        const nth = files.length > 1 ? ` (${i + 1})` : "";
        return new File([file], `${base} ${stamp(at)}${nth}.${ext}`,
                        { type: file.type, lastModified: file.lastModified });
    });
}
