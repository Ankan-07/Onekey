// Dashboard provider branding and credential fields.
// Never mirror provider model IDs or infer availability here.
export interface ProviderMeta {
  slug: string;
  name: string;
  /** One-line positioning used on provider cards / landing. */
  tagline: string;
  /** Optional extra copy for the connect dialog. */
  notes?: string;
  /** Shown when a provider may log prompts (e.g. free tiers). */
  promptLoggingWarning?: string;
  /** Prefix hint for API key format in the connect dialog. */
  authPrefix?: string;
  /** Where the backend proxies requests for this provider. */
  baseUrl: string;
  /** Domain used to resolve the real company logo via favicon service. */
  domain: string;
  /** Local icon override when the favicon is poor or wrong (e.g. Gemini). */
  iconUrl?: string;
  /** Extra credential fields required beyond api_key (e.g. account_id). */
  credentialFields?: string[];
  /** Billing model hint shown on provider cards. */
  providerType?: ProviderType;
}

export type ProviderType = "permanent_free" | "trial_credits" | "usage_based";

export const PROVIDER_TYPE_LABELS: Record<ProviderType, string> = {
  permanent_free: "Free tier",
  trial_credits: "Trial credits",
  usage_based: "Usage based",
};

export function providerTypeBadgeVariant(
  type: ProviderType
): "success" | "warning" | "outline" {
  if (type === "permanent_free") return "success";
  if (type === "trial_credits") return "warning";
  return "outline";
}

// ---------------------------------------------------------------------------
// PROVIDERS — mirrors registry.py's PROVIDERS dict (12 entries).
// ---------------------------------------------------------------------------
export const PROVIDERS: ProviderMeta[] = [
  {
    slug: "gemini",
    name: "Gemini",
    tagline: "Google’s multimodal language models.",
    baseUrl: "generativelanguage.googleapis.com",
    domain: "gemini.google.com",
    iconUrl: "/icons/gemini.png",
  },
  {
    slug: "groq",
    name: "Groq",
    tagline: "Accelerated inference for open language models.",
    baseUrl: "api.groq.com",
    domain: "groq.com",
    iconUrl: "/icons/groq.ico",
  },
  {
    slug: "cerebras",
    name: "Cerebras",
    tagline: "Wafer-scale speed for Llama- and Qwen-class open models.",
    baseUrl: "api.cerebras.ai",
    domain: "cerebras.ai",
    iconUrl: "/icons/cerebras.ico",
  },
  {
    slug: "mistral",
    name: "Mistral",
    tagline: "Efficient European frontier models, open-weight roots.",
    baseUrl: "api.mistral.ai",
    domain: "mistral.ai",
    iconUrl: "/icons/mistral.svg",
  },
  {
    slug: "deepseek",
    name: "DeepSeek",
    tagline: "Reasoning-first models that rival closed frontier labs.",
    baseUrl: "api.deepseek.com",
    domain: "deepseek.com",
    iconUrl: "/icons/deepseek.svg",
  },
  {
    slug: "openrouter",
    name: "OpenRouter",
    tagline: "A shared catalog of free and paid models.",
    baseUrl: "openrouter.ai",
    domain: "openrouter.ai",
    iconUrl: "/icons/openrouter.svg",
  },
  {
    slug: "together",
    name: "Together",
    tagline: "Open-source model hosting at production scale.",
    baseUrl: "api.together.xyz",
    domain: "together.ai",
    iconUrl: "/icons/together.ico",
  },
  {
    slug: "cohere",
    name: "Cohere",
    tagline: "Enterprise-grade Command models, OpenAI-compatible.",
    baseUrl: "api.cohere.ai",
    domain: "cohere.com",
    iconUrl: "/icons/cohere.ico",
  },
  {
    slug: "nim",
    name: "NVIDIA NIM",
    tagline: "NVIDIA-hosted open models via the NIM OpenAI-compatible API.",
    baseUrl: "integrate.api.nvidia.com",
    domain: "nvidia.com",
    // No local icon — favicon from nvidia.com is fine
  },
  {
    slug: "sambanova",
    name: "SambaNova",
    tagline: "Enterprise-speed Llama inference on SambaNova Cloud.",
    baseUrl: "api.sambanova.ai",
    domain: "sambanova.ai",
  },
  {
    slug: "hf",
    name: "Hugging Face",
    tagline: "Open models via the Hugging Face inference router.",
    baseUrl: "router.huggingface.co",
    domain: "huggingface.co",
  },
  {
    slug: "cf",
    name: "Cloudflare",
    tagline: "Workers AI models on Cloudflare's global edge.",
    baseUrl: "api.cloudflare.com",
    domain: "cloudflare.com",
    credentialFields: ["account_id"],
  },
];

// ---------------------------------------------------------------------------
export const TOTAL_PROVIDERS = PROVIDERS.length;

/** All provider slugs from the static catalog. */
export const PROVIDER_SLUGS = PROVIDERS.map((p) => p.slug);

/** Real company logo via DuckDuckGo's favicon service (no API key needed). */
export function logoUrl(domain: string): string {
  return `https://icons.duckduckgo.com/ip3/${domain}.ico`;
}
