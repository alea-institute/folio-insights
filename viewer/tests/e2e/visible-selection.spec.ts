import { expect, test, type Locator } from '@playwright/test';
import { mockApi, task, unit } from './mock-api';

const many = Array.from({ length: 60 }, (_, i) => i + 1);

/** In view, and not covered: what the reader sees at its middle is the element itself. */
const seen = (el: Locator) => expect.poll(() => el.evaluate((node) => {
	const { x, y, width, height } = node.getBoundingClientRect();
	const top = document.elementFromPoint(x + width / 2, y + Math.min(height / 2, 12));
	return node.contains(top);
})).toBe(true);

test('/review: J and K keep the selected unit in view', async ({ page }) => {
	await mockApi(page, ({ path }) => path === '/units' ? { json: many.map((n) => unit(`U${n}`)) } : undefined);
	await page.goto('/review');
	await expect(page.getByText('Text of U1', { exact: true })).toBeAttached();
	for (let i = 0; i < 30; i++) await page.keyboard.press('j');
	const selected = page.locator('.unit-card.selected');
	await expect(selected).toContainText('Text of U31');
	await seen(selected);
	for (let i = 0; i < 25; i++) await page.keyboard.press('k');
	await expect(selected).toContainText('Text of U6');
	await seen(selected);
});

test('/tasks: the tree marks the selected task and J keeps it in view', async ({ page }) => {
	await mockApi(page, ({ path }) => path.endsWith('/tasks/tree')
		? { json: many.map((n) => task(`T${n}`)) } : undefined);
	await page.goto('/tasks');
	const selected = page.locator('.tree-node-content[aria-selected="true"]');
	await expect(selected).toHaveText(/^Task T1\b/);
	for (let i = 0; i < 40; i++) await page.keyboard.press('j');
	await expect(selected).toHaveCount(1);
	await expect(selected).toHaveText(/^Task T41\b/);
	await seen(selected);
	await expect(selected).not.toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
});
