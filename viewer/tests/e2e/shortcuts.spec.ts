import { test, expect, type Page } from '@playwright/test';
import { mockApi, task, writes, type Answer, type Call } from './mock-api';

const pages = [
	{ path: '/review', ready: 'Text of A-1' },
	{ path: '/tasks', ready: 'Text of T1-1' },
];

async function open(page: Page, path: string, ready: string, answer?: (call: Call) => Answer) {
	const calls = await mockApi(page, answer);
	await page.goto(path);
	await expect(page.getByText(ready)).toBeAttached();
	return calls;
}

/** Give a wrongly sent request time to arrive, then list what was written. */
async function settled(page: Page, calls: Parameters<typeof writes>[0]) {
	await page.waitForTimeout(300);
	return writes(calls);
}

for (const { path, ready } of pages) {
	test(`${path}: browser and system key combinations decide nothing`, async ({ page }) => {
		const calls = await open(page, path, ready);
		for (const modifier of ['Control', 'Meta', 'Alt']) {
			for (const key of ['a', 'r', 'Shift+A']) {
				// Ctrl+R and Cmd+R would reload the page if the browser saw them.
				await page.evaluate(([mod, k]) => window.dispatchEvent(new KeyboardEvent('keydown', {
					key: k.split('+').pop(), shiftKey: k.includes('+'), ctrlKey: mod === 'Control',
					metaKey: mod === 'Meta', altKey: mod === 'Alt', bubbles: true,
				})), [modifier, key]);
			}
		}
		expect(await settled(page, calls)).toEqual([]);
	});

	test(`${path}: keys behind an open dialog decide nothing`, async ({ page }) => {
		const calls = await open(page, path, ready);
		await page.keyboard.press('?');
		await expect(page.getByRole('dialog', { name: 'Keyboard shortcuts' })).toBeVisible();
		for (const key of ['a', 'r', 'Shift+A']) await page.keyboard.press(key);
		expect(await settled(page, calls)).toEqual([]);

		await page.keyboard.press('Escape');
		await expect(page.getByRole('dialog')).toHaveCount(0);
		await page.keyboard.press('r');
		await expect.poll(() => writes(calls).length).toBe(1);
	});

	test(`${path}: Tab moves from control to control`, async ({ page }) => {
		await open(page, path, ready);
		const seen = new Set<string | number>();
		for (let i = 0; i < 12; i++) {
			await page.keyboard.press('Tab');
			seen.add(await page.evaluate(() => {
				const el = document.activeElement!;
				return el.getAttribute('aria-label') || el.textContent!.trim().slice(0, 40);
			}));
		}
		expect(seen.size).toBeGreaterThan(8);
	});

	test(`${path}: Ctrl+F goes to the tree's search field`, async ({ page }) => {
		await open(page, path, ready);
		await page.keyboard.press('ControlOrMeta+f');
		await expect(page.locator('.filter-input')).toBeFocused();
	});
}

test('/review: a unit reached with Tab is the one a decision key acts on', async ({ page }) => {
	const calls = await open(page, '/review', 'Text of A-1');
	const second = page.getByRole('listitem').filter({ hasText: 'Text of A-2' });
	for (let i = 0; i < 40 && !(await second.evaluate((el) => el === document.activeElement)); i++) {
		await page.keyboard.press('Tab');
	}
	await expect(second).toBeFocused();
	await page.keyboard.press('r');
	await expect.poll(() => writes(calls)).toEqual(['POST /units/A-2/review?corpus=alpha']);
});

test('/tasks: Tab stays inside the export dialog', async ({ page }) => {
	await open(page, '/tasks', 'Text of T1-1', ({ path }) => path.endsWith('/tasks/tree')
		? { json: [task('T1', { review_status: 'approved' })] } : undefined);
	await page.keyboard.press('x');
	const dialog = page.getByRole('dialog');
	await expect(dialog).toBeVisible();
	const seen = new Set<string | number>();
	for (let i = 0; i < 12; i++) {
		await page.keyboard.press('Tab');
		await expect(dialog.locator(':focus')).toHaveCount(1);
		seen.add(await dialog.locator(':focus').evaluate((el) => [...document.querySelectorAll('*')].indexOf(el)));
	}
	expect(seen.size).toBeGreaterThan(4);
});
