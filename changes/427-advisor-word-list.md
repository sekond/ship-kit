patch
### Fixed

- **The advisor's word list knows more plain questions about money and a login (#427).** A worker's question
  such as "Should the export be free?", "Should the shop accept credit cards?", "Which VAT rate applies?",
  "5EUR or 6EUR?", "Combien coûte l'export ?", "Should a visitor need an account?", "log on again" or "Which
  OTP provider?" now waits for the owner, as the prompt already asked. "Free text", "take into account" and
  "the log on the server" stay ordinary.
- **A confirming comment that GitHub took counts although its call failed (#427).** When the call that posts
  "The build goes on with the advisor's `[decision]`" fails, the loop reads the issue once more. If the
  comment stands there, the worker goes on; before, the issue blocked under a comment that said otherwise.
