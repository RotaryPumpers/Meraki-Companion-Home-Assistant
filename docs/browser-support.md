# Dashboard browser support — 0.6.6

Viewing the dashboard needs iOS or iPadOS 15.4 or newer (Safari 15.4+), or a current Chrome, Edge or Firefox. Tested on an iPhone 6s with iOS 15.8.

The owner confirmed the dashboard, live readings and Care in Safari on iOS 15.8.8.

## Source review

Reviewed `app.js` and `record-values.js` for syntax, built-ins and browser APIs against Safari 15.4. No remaining use of an API newer than Safari 15.4 was found. The earlier 0.6.6 change replaced `AbortSignal.timeout()` with an `AbortController` and a cleared timer covering both fetch and response parsing.

The newest required features are `Array.at()`, `Array.findLast()`, `structuredClone()` and native dialog `showModal()`. All shipped in Safari 15.4. Optional chaining, nullish coalescing/assignment, logical assignment, `flatMap()`, `Object.fromEntries()`, ResizeObserver, Path2D, Canvas APIs, Blob/File operations and the remaining used built-ins predate or meet that baseline. No additional replacement in those two files was necessary.

Reference: [WebKit's Safari 15.4 feature notes](https://webkit.org/blog/12445/new-webkit-features-in-safari-15-4/).

## Early compatibility message

`browser.js` uses older JavaScript syntax and probes the required syntax and baseline APIs before loading either dashboard script. An unsupported browser sees only:

> This browser is too old for Meraki Companion. Update to iOS 15.4 or newer.

It starts no dashboard polling or machine action. Script download failures use a separate reload message, not the old-browser message. Synthetic tests remove each baseline feature and reject modern syntax, and also verify supported browsers load the scripts in order without AbortSignal.timeout.
