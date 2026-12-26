/** What the server reads (`_ALL_ACCEPTED` in api/routes/upload.py). It refuses a whole upload over one other file. */
export const SOURCE_EXTENSIONS =
	'.md,.txt,.docx,.pdf,.html,.htm,.rtf,.eml,.msg,.xml,.csv,.xlsx,.tsv,.wpd,.zip'.split(',');

/** Files an operating system or an office program leaves in a folder. */
const CLUTTER = /^(\.|~\$|thumbs\.db$|desktop\.ini$)/i;

/**
 * Split a selection into the files to send and the names of those the server cannot read.
 * The server stores bare names, so files that share one get their folder's name in front:
 * `smith/exhibit.md` and `jones/exhibit.md` would otherwise replace each other.
 */
export function pickSources(files: Iterable<File>): { send: File[]; skipped: string[] } {
	const real = [...files].filter((f) => !CLUTTER.test(f.name));
	const readable = real.filter((f) => SOURCE_EXTENSIONS.some((ext) => f.name.toLowerCase().endsWith(ext)));
	const uses = new Map<string, number>();
	for (const f of readable) uses.set(f.name.toLowerCase(), (uses.get(f.name.toLowerCase()) ?? 0) + 1);
	const send = readable.map((f) => {
		// The first folder is the one the user picked; the others tell the files apart.
		const folders = f.webkitRelativePath.split('/').slice(1, -1);
		if (uses.get(f.name.toLowerCase()) === 1 || folders.length === 0) return f;
		return new File([f], [...folders, f.name].join(' - '), { type: f.type });
	});
	return { send, skipped: real.filter((f) => !readable.includes(f)).map((f) => f.name) };
}

/** "3 files skipped: a.jpg, b.png, c.mov." */
export function skippedMessage(names: string[]): string {
	const shown = names.slice(0, 5).join(', ') + (names.length > 5 ? `, and ${names.length - 5} more` : '');
	return `${names.length} ${names.length === 1 ? 'file' : 'files'} skipped: ${shown}. Upload supported formats only.`;
}
