-- Keep one personal selection per user and model. Never promote defaults to selections.
-- Run as one transaction so inserts cannot race the constraint change.
LOCK TABLE public.user_models IN ACCESS EXCLUSIVE MODE;

-- Prefer explicit user additions to legacy overrides, then enabled and highest priority.
WITH ranked AS (
    SELECT id, row_number() OVER (
        PARTITION BY user_id, model_entry
        ORDER BY is_custom DESC, enabled DESC, priority ASC, id ASC
    ) AS position
    FROM public.user_models
)
DELETE FROM public.user_models
WHERE id IN (SELECT id FROM ranked WHERE position > 1);

ALTER TABLE public.user_models
    DROP CONSTRAINT uq_user_model_tier,
    ADD CONSTRAINT uq_user_model UNIQUE (user_id, model_entry),
    ADD COLUMN available boolean;
