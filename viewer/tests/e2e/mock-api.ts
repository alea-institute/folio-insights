import type { Page } from '@playwright/test';

/** One request the page sent to the API. */
export interface Call {
	method: string;
	path: string;
	query: URLSearchParams;
	body: any;
}
/** What a test answers with; `undefined` means the default answer, status 0 an unreachable server. */
export type Answer = { status?: number; json?: unknown; delay?: number } | undefined;

export const unit = (id: string, over: object = {}) => ({
	id, text: `Text of ${id}`, original_span: { start: 0, end: 3, source_file: `${id}.md` },
	unit_type: 'principle', source_file: 'a.md', source_section: [], folio_tags: [],
	surprise_score: 0.1, confidence: 0.9, content_hash: 'h', review_status: 'unreviewed',
	edited_text: null, reviewer_note: '', reviewed_at: null, ...over,
});
export const concept = (iri: string) => ({
	iri, label: `Concept ${iri}`, branch: '', unit_count: 2, children: [],
});
export const corpus = (id: string, over: object = {}) => ({
	id, name: `Corpus ${id}`, file_count: 1, processing_status: 'completed',
	last_processed: null, created_at: '2026-01-01T00:00:00+00:00', ...over,
});
/** A task as `GET .../tasks/tree` returns it: nested, without a path. */
export const task = (id: string, over: object = {}) => ({
	id, label: `Task ${id}`, folio_iri: `https://folio.example/${id}`, parent_id: null, unit_count: 2,
	review_status: 'unreviewed', has_contradictions: false, has_orphans: false,
	is_jurisdiction_sensitive: false, is_procedural: false, canonical_order: null, is_manual: false,
	is_task: true, depth: 0, children: [], ...over,
});
/** A task as `GET .../tasks/{id}` returns it. */
export const taskDetail = (id: string, over: object = {}) => ({
	id, label: `Task ${id}`, folio_iri: `https://folio.example/${id}`, parent_task_id: null,
	is_procedural: false, canonical_order: null, is_manual: false, review_status: 'unreviewed',
	unit_type_counts: {}, has_contradictions: false, confidence: 0, ...over,
});

function defaultAnswer({ path, query, body }: Call): unknown {
	const review = path.match(/^\/units\/([^/]+)\/review$/);
	if (review) return unit(review[1], { review_status: body.status, edited_text: body.edited_text ?? null });
	const [, taskPath] = path.match(/^\/corpus\/[^/]+\/(.*)$/) ?? [];
	if (taskPath === 'tasks/tree') {
		return [task('T1', { children: [task('T1a', { parent_id: 'T1', depth: 1 })] }), task('T2')];
	}
	if (path.startsWith('/corpora/') && path.endsWith('/files')) {
		return [{ filename: `${path.split('/')[2]}.md`, size_bytes: 10, format: 'md' }];
	}
	if (taskPath === 'tasks/bulk-approve') return { approved_count: 2, task_ids: [] };
	if (taskPath === 'tasks' && body) return taskDetail('new', { label: body.label, is_manual: true });
	if (taskPath === 'discovery/stats') {
		return { total_tasks: 3, total_subtasks: 1, total_units_assigned: 2, orphan_count: 0, contradiction_count: 0, contradictions_resolved: 0, review_progress_pct: 0, by_confidence: {}, by_unit_type: {}, source_coverage: {} };
	}
	const [, taskId, part] = taskPath?.match(/^tasks\/([^/]+)(?:\/(units|review))?$/) ?? [];
	if (part === 'units') {
		return [unit(`${taskId}-1`), unit(`${taskId}-2`, { unit_type: 'pitfall' }), unit(`${taskId}-3`)];
	}
	if (taskId) return taskDetail(taskId, { review_status: body?.status ?? 'unreviewed' });

	switch (path) {
		case '/corpora':
			return [corpus('alpha'), corpus('beta')];
		case '/review/stats':
			return { total: 2, approved: 0, rejected: 0, edited: 0, unreviewed: 2, by_confidence: { high: 2, medium: 0, low: 0 } };
		case '/tree':
			return [concept('A'), concept('B')];
		case '/units':
			return [1, 2].map((n) => unit(`${query.get('concept_iri')}-${n}`));
		case '/source':
			return { found: true, file_path: query.get('file'), section_breadcrumb: '', text: `Source of ${query.get('file')}`, span_start_in_context: 0, span_end_in_context: 6 };
		case '/units/bulk-approve':
			return { approved_count: 2, unit_ids: [] };
		default:
			return [];
	}
}

/** Answer every API request in the browser, and record it. Nothing leaves the test. */
export async function mockApi(page: Page, answer: (call: Call) => Answer = () => undefined): Promise<Call[]> {
	const calls: Call[] = [];
	await page.route('**/*', async (route) => {
		const request = route.request();
		const url = new URL(request.url());
		if (url.origin !== 'http://127.0.0.1:4173') return route.abort();
		if (!url.pathname.startsWith('/api/')) return route.continue();
		let body: unknown = null;
		try { body = request.postDataJSON(); } catch { /* not JSON */ }
		const call: Call = { method: request.method(), path: url.pathname.replace('/api/v1', ''), query: url.searchParams, body };
		calls.push(call);
		const reply = answer(call) ?? { json: defaultAnswer(call) };
		if (reply.delay) await new Promise((done) => setTimeout(done, reply.delay));
		if (reply.status === 0) return route.abort();
		await route.fulfill({ status: reply.status ?? 200, json: reply.json ?? null }).catch(() => {});
	});
	return calls;
}

/** Requests that change something, as "METHOD path?query". */
export const writes = (calls: Call[]) =>
	calls.filter((c) => c.method !== 'GET').map((c) => `${c.method} ${c.path}${c.query.size ? `?${c.query}` : ''}`);
