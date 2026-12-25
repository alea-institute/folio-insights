/**
 * Tell which of several overlapping loads is the newest, so a slow, older answer cannot replace
 * a newer one. Call the returned function when a load starts; what it returns says, once the
 * answer arrives, whether that load is still the newest.
 */
export function newestLoad(): () => () => boolean {
	let newest = 0;
	return () => {
		const mine = ++newest;
		return () => mine === newest;
	};
}
