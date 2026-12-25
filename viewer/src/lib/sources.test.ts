import { describe, expect, it } from 'vitest';
import { pickSources, skippedMessage } from './sources';

function file(path: string): File {
	const f = new File([path], path.split('/').pop()!);
	Object.defineProperty(f, 'webkitRelativePath', { value: path.includes('/') ? path : '' });
	return f;
}
const pick = (...paths: string[]) => {
	const { send, skipped } = pickSources(paths.map(file));
	return { send: send.map((f) => f.name), skipped };
};

describe('pickSources', () => {
	it('drops clutter silently and names other unsupported files', () => {
		expect(pick('m/.DS_Store', 'm/~$brief.docx', 'm/Thumbs.db', 'm/a.PDF', 'm/b.jpg')).toEqual({
			send: ['a.PDF'],
			skipped: ['b.jpg'],
		});
	});
	it('tells files with one name apart by folder', () => {
		expect(pick('m/x.md', 'm/a/x.md', 'm/b/c/X.md', 'm/b/only.md').send).toEqual([
			'x.md', 'a - x.md', 'b - c - X.md', 'only.md',
		]);
	});
	it('keeps the content of a renamed file', async () => {
		const { send } = pickSources([file('m/a/x.md'), file('m/b/x.md')]);
		expect(await Promise.all(send.map((f) => f.text()))).toEqual(['m/a/x.md', 'm/b/x.md']);
	});
});

it('lists at most five skipped files', () => {
	expect(skippedMessage([...'abcdefg'])).toBe('7 files skipped: a, b, c, d, e, and 2 more. Upload supported formats only.');
});
