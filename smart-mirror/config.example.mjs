// Copy to config.local.mjs (ignored by Git) only if needed.
// This is client-side config: anyone with access to this local server can read it.
// Never expose this preview server publicly; an API key is not a user login.
export default {userId:'default',pollMs:600000,apiKey:''};
