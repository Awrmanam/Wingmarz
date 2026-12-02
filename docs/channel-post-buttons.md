# Inline post buttons for Wingmarz

This feature is isolated from payment, inventory, wallets and KYC.

## Requirements

- Install the branch with the existing Python 3.10 virtual environment and `aiogram==3.25.0`.
- Make the Wingmarz bot a channel admin with **Edit Messages**. This can add URL buttons even to existing channel posts. Do not share the bot token.
- The editor is accessible only to `SUDO_ADMINS` in a private conversation with the bot.

## Owner workflow

1. Open `/postbuttons`, or **Settings & Appearance > Channel Post Buttons** from the sudo dashboard.
2. Forward a channel post, or paste its `https://t.me/channel/123` or `https://t.me/c/123/456` link.
3. Add a button label and choose the destination:
   - **Buy reseller plan**: `https://t.me/<this-bot>?start=buy_reseller`
   - **Buy Fastly account**: `https://t.me/<this-bot>?start=buy_fastly`
   - **Custom HTTPS/HTTP link**: for example, the original Mirza `ثبت سفارش` button
4. Select blue, green or default styling, and continue adding buttons (up to 100). Choose one or two columns.
5. Check the preview and explicitly confirm. Only the original post's inline keyboard is modified; no text/photo/caption editing or reposting.

## Existing Mirza buttons

Telegram Bot API cannot directly fetch the existing reply markup of an arbitrary post from a public message link. The editor attempts to import **URL-only** inline buttons from the forward, or a temporary forwarded copy of the channel post. It deletes the temporary copy. **If no old buttons can be recovered, editing will replace the old keyboard.** Enter the Mirza button's original title and URL first, then add Wingmarz's blue `دریافت نمایندگی` button, and confirm the preview.

Callback buttons belonging to other bots cannot be transferred safely. They must be reconstructed as URLs to the original bot's entry point instead.

## Customer behavior

- `start=buy_fastly` opens the same Fastly storefront used inside the bot; existing checkout/KYC rules still apply.
- `start=buy_reseller` lists existing active reseller plans and uses the existing **admin** order callback for an existing reseller, or the existing **public** callback for a new buyer.
- Existing purchase panels, payment confirmation, accounts, databases and message text remain unchanged.

## Navigation cleanup

The global outgoing-message decorator no longer injects an extra `لغو` when the screen already has a visible `بازگشت`. Explicit task-specific cancellation buttons remain intact.

## Production acceptance

- Run compile and regression tests (see `.github/workflows/channel-post-buttons.yml`).
- Verify `/start`, reseller purchase flow, Fastly, staff-only access, one/two-column presentation and a private test channel first.
- Check an old channel post with a Mirza URL button: preview must include the old button and the new Wingmarz button before confirming.
- Keep a backup of `.env` and SQLite before deploying; the patch does not change schema.
