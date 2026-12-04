# Wingmarz — Broadcast targeting and genuine forwarding

This change builds on the deployed-style persistent broadcast outbox. It does
not replace legacy reseller campaigns, scheduler, finance, panel, or Fastly.

## In the bot

Sudo admin -> Users and Access -> Broadcast -> choose:
- **All bot users**: registered private-chat users plus recovered known IDs
  from orders, trial accounts, support, Fastly, PAYG and reseller panels.
- **Non-buyers**: known users who have *no recorded completed/approved
  fixed-plan purchase, allocated Fastly order, approved PAYG top-up, or any
  historical reseller/PAYG panel*. Pending/rejected orders don't count as
  purchases. Sudo admins are excluded from this first-purchase audience.
- **All resellers**: existing reseller audience, including inactive panels.
- **Active resellers**: existing reseller audience with an active panel.

The last two existing choices are unchanged.

## Compose a campaign

Send a plain text message, Photo with optional caption, or forward ONE Telegram
post to the private bot conversation. The bot attempts a test forward to you
before queuing, displays a preview and the audience count, and requires
explicit final confirmation.

The real forward uses Telegram **forwardMessage**, so source/channel
attribution is preserved where Telegram permits it. Telegram won't forward
protected content and does not support custom inline reply_markup in the
forwardMessage method. For a tailored Telegram button below an ad, use a
regular text/photo broadcast instead. Customers can always disable marketing
with `/unsubscribe`; that preference applies to the all-user and non-buyer
campaigns and is checked again when delivering.

**Keep the original forwarded message in your private bot chat until the
campaign completes.** Deleting it for everyone may break later forwards.
The bot must be permitted to access the forwarding source.

## Purchase attribution caveats

- The bot cannot see sales through unrelated services or separate apps.
  Non-buyers means no *recorded purchase in Wingmarz's local database*,
  not proof that a person has never bought anything from Arman Store.
- Historical panel owners without an associated order are excluded
  conservatively, since they may be legacy paid resellers.
- Customers who buy while a campaign is still sending are rechecked
  at delivery; those who are no longer eligible won't receive that campaign.
- All-recipient broadcasts can only reach users the bot knows and whom
  Telegram allows it to message. Unknown pre-installation visitors cannot
  be recovered retroactively.
- Marketing opt-outs, blocked user handling, queue pause/resume and error
  accounting remain in the durable outbox. Forwarded posts do not carry the
  bot's ordinary opt-out button because Telegram forbids custom markup
  in `forwardMessage`.

## Release safety

- Create a SQLite backup and retain existing Fastly encryption variables.
- No existing orders or inventory should change.
- Run all Python 3.10/3.11 regression tests.
- Test with the owner's account and one test buyer before a large campaign.
- Run a small non-buyer forward campaign and verify the source label,
  recipient filtering, counters, pause/resume, and `/unsubscribe`.
