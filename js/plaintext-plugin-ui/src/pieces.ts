/**
 * What the reader draws, made out of the ranges it has read.
 *
 * A piece is a run of lines with the number of its first one: a section, when
 * the file has been divided, or a stretch read from the start when it has not.
 * Pure, so that the line arithmetic — the one thing a cited "lines 120–158"
 * depends on — is tested without a browser.
 */
import type { Chunk, Section } from "./items";
import {
    breaksIn, byteLength, characterEnd, lastBreak, paragraphEnd, splitLines,
    type Decoder,
} from "./text";

export interface Piece {
    key: string;
    /** The section this piece is, with its index — absent before division. */
    section?: Section;
    index?: number;
    /** The number of its first line. */
    firstLine: number;
    /** Whether its first line goes on from the piece before: a line longer
     *  than a section is divided, and its later pieces carry no new number. */
    continued: boolean;
    /** Blank lines between the piece before and this one. The plugin puts
     *  every line with something on it into a section, so what lies between
     *  two of them is blank. */
    gapBefore: number;
    lines: string[];
}

/** The text a piece was painted in: its lines joined by single breaks. */
export function textOfPiece(piece: Piece): string {
    return piece.lines.join("\n");
}

/** The number of a piece's last line. */
export function lastLineOf(piece: Piece): number {
    return piece.firstLine + Math.max(0, piece.lines.length - 1);
}

/** The sections of one chunk, decoded out of the chunk's bytes. */
export function sectionPieces(bytes: Uint8Array, chunk: Chunk,
                              sections: readonly Section[], decoder: Decoder): Piece[] {
    const out: Piece[] = [];
    for (let i = chunk.from; i <= chunk.to; i++) {
        const section = sections[i];
        const before = sections[i - 1];
        const text = decoder.decode(bytes.subarray(section.start - chunk.start,
                                                   section.end - chunk.start));
        const continued = Boolean(before && before.lastLine === section.firstLine);
        out.push({
            key: `s${section.number}`,
            section,
            index: i,
            firstLine: section.firstLine,
            continued,
            gapBefore: continued ? 0
                : Math.max(0, section.firstLine - (before ? before.lastLine : 0) - 1),
            lines: splitLines(text),
        });
    }
    return out;
}

/** A stretch read from the start of an undivided file, and where the next
 *  one begins. */
export interface Stretch {
    piece: Piece;
    /** Byte offset of the next stretch, and the number of its first line. */
    next: number;
    nextLine: number;
    /** Whether the next stretch begins inside this one's last line. */
    nextContinues: boolean;
}

/**
 * The stretch in `bytes`, read at `offset` of an undivided file: up to the last
 * line break (for Markdown, the last blank line in its second half), or — a
 * line longer than a whole range — up to the last whole character. `atEnd`
 * says these bytes run to the end of the file, so all of them are taken.
 */
export function stretchOf(bytes: Uint8Array, offset: number, firstLine: number,
                          continued: boolean, decoder: Decoder, markdown: boolean,
                          atEnd: boolean): Stretch {
    let take = bytes.length;
    if (!atEnd) {
        const cut = lastBreak(bytes, decoder.encoding);
        take = cut > 0 ? cut : characterEnd(bytes, decoder.encoding);
    }
    let text = decoder.decode(bytes.subarray(0, take));
    if (markdown && !atEnd) {
        const at = paragraphEnd(text);
        if (at < text.length) {
            text = text.slice(0, at);
            take = byteLength(text, decoder.encoding);
        }
    }
    const breaks = breaksIn(text);
    const endsWithBreak = /[\r\n]$/.test(text);
    return {
        piece: {
            key: `o${offset}`,
            firstLine,
            continued,
            gapBefore: 0,
            lines: splitLines(text),
        },
        next: offset + take,
        nextLine: firstLine + breaks,
        nextContinues: !endsWithBreak && take > 0,
    };
}
