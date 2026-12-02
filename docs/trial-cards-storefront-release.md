# Wingmarz trial delivery, channel buttons and Fastly UX

This feature extends feature/channel-post-buttons-20261202, derived from the deployed Fastly release.

## Owner workflow
- In private Telegram chat, use /postbuttons, select a channel post, review the automatically proposed trial/reseller/Fastly/support buttons, add or edit shortcuts, and confirm before changing a channel post.
- Use the support settings button in that editor to save an @username or HTTPS link. The editor attempts to preserve existing channel URL buttons; where unavailable, add the original Mirza button manually before confirming.
- Use /trialcard to upload a Photo, see the dummy preview QR, or restore the standard dark background.
- From the existing test configuration admin screen, enable independent per-service trials only after verifying each Rebecca service is correctly registered.

## Behavior
- A trial delivers a private image with a QR, username, quota and UTC expiry; below it, native copy-link and configuration download actions. It automatically falls back to the existing text result if rendering fails.
- The per-service quota is OFF BY DEFAULT. When enabled, a user may receive a different trial for each Rebecca service, but cannot repeat the same service inside the configured cooldown. Persistent SQLite reservation prevents duplicate simultaneous issuance.
- Unknown provider outcomes retain a pending reservation until manually investigated to avoid creating duplicate accounts.
- Fastly product listings, FAQ, quantity choices and private copy buttons improve purchase UX without changing payment, KYC, encryption, allocation or customer wallet logic.

## Release checklist
1. Back up SQLite and .env, and preserve FASTLY_STORE_FERNET_KEY unchanged.
2. Install requirements into the same .venv that the systemd service uses (pinned Pillow and qrcode are new).
3. Run the full test suite and staging bot before deploying to the live seller bot.
4. Confirm the existing Mirza URL button is present in the preview before channel-post edits.
5. Test free_trial, buy_reseller and buy_fastly bot deep links from a real buyer account.
6. Upload a background through /trialcard; preview; create a staged ProMax test and scan its QR.
7. Test the same-service duplicate guard and eligibility of a different Rebecca service.
8. Test Telegram file permissions, Fastly receipt payment/KYC and private credential copy buttons.

## Boundaries
- Telegram Bot API cannot always recover the existing keyboard on an arbitrary channel post. Missing buttons must be recreated before applying.
- If the provider exposes only a subscription URL, the bot cannot safely expand it into individual configurations without a separate trusted provider API; it still provides the subscription and any links returned by the provider.
- Telegram bot chats are not end-to-end encrypted.
- Color styles require a compatible Telegram client.
- No existing database or Fastly encryption key is deleted/replaced by these changes.
