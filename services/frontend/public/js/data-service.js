// Every request the page makes, in one place (the course's DataService pattern: the React version keeps this file
// almost as is). Paths are relative: nginx forwards /api/* to the API container and /agent/* to the agent
// container (services/frontend/nginx.conf), so the page needs no addresses and works the same on a laptop or a VM.

const API = "/api";
const AGENT = "/agent";

async function request(url, options = {}) {
  const resp = await fetch(url, options);
  if (!resp.ok) {
    let detail = "";
    try { detail = (await resp.json()).detail ?? ""; } catch { detail = await resp.text().catch(() => ""); }
    const err = new Error(`${resp.status}: ${String(detail).slice(0, 400) || resp.statusText}`);
    err.status = resp.status;
    throw err;
  }
  return resp.json();
}

const post = (url, body) => request(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export const DataService = {
  // ---- the agents (services/agent) ----
  /** GET /agent/health -> {status, model, lenses, fake_lenses, api_url, web_search} */
  agentHealth: () => request(`${AGENT}/health`),
  /** GET /agent/lenses -> ["artist", "historical", ...] */
  lenses: () => request(`${AGENT}/lenses`),
  /** POST /agent/exhibits/jobs: ExhibitRequest -> {id}; the run continues in the background (2–3 minutes) */
  startExhibit: (req) => post(`${AGENT}/exhibits/jobs`, req),
  /** GET /agent/exhibits/jobs/{id} -> {status: running|done|failed, progress: [{seconds, message}], result, error} */
  job: (id) => request(`${AGENT}/exhibits/jobs/${encodeURIComponent(id)}`),
  /** POST /agent/exhibits/refine/jobs: {exhibit, feedback, keep} -> {id}; only the curator again (~40 s), polled like a job */
  refine: (body) => post(`${AGENT}/exhibits/refine/jobs`, body),

  // ---- the API (services/api) ----
  /** GET /api/health -> {status, catalog_size, versions: {...}} */
  apiHealth: () => request(`${API}/health`),
  /** GET /api/artworks/{id} -> Artwork (the full catalog record) */
  artwork: (id) => request(`${API}/artworks/${encodeURIComponent(id)}`),
  /** POST /api/artworks/neighbours: {artwork_ids, k} -> {id: [[other_id, cosine], ...]}, the k most alike among them */
  neighbours: (artworkIds, k = 3) => post(`${API}/artworks/neighbours`, { artwork_ids: artworkIds, k }),
  /** GET /api/artworks/{id}/tags -> PaintingTags, or null when the painting has none (404) */
  tags: (id) => request(`${API}/artworks/${encodeURIComponent(id)}/tags`).catch((e) => (e.status === 404 ? null : Promise.reject(e))),
  /** The painting's image, served by the API from the versioned dataset. Derived from the id so the page can show
   *  thumbnails before it has fetched the record; the rule mirrors preprocess: AIC "aic:<n>" -> images/<n>.jpg,
   *  WikiArt "wikiart:<n>" -> images/wikiart-<n>.jpg (the two id spaces overlap, hence the prefix). */
  imageUrl: (artworkId) => {
    const [source, n] = artworkId.includes(":") ? artworkId.split(":", 2) : ["aic", artworkId];
    return `${API}/images/${source === "aic" ? "" : encodeURIComponent(source) + "-"}${encodeURIComponent(n)}.jpg`;
  },
};
