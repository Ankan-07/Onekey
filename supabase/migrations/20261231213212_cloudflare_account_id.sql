-- Store the account required by Workers AI. Never mix it into API key labels.
-- Existing Cloudflare credentials remain readable until the user reconnects.
ALTER TABLE public.provider_keys
    ADD COLUMN account_id varchar(32),
    ADD CONSTRAINT ck_provider_keys_cloudflare_account
    CHECK (account_id IS NULL OR (provider = 'cf' AND account_id ~ '^[0-9A-Fa-f]{32}$'));
