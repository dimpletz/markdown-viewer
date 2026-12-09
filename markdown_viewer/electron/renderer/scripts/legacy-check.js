/**
 * Legacy browser check.
 * Detect browsers that lack the ES6 runtime features our baseline needs and show a friendly
 * message instead of a broken page. Feature detection is used rather than compiling a probe
 * with `new Function`, which the Content-Security-Policy (no 'unsafe-eval') forbids.
 */
(function () {
  "use strict";
  const supportsBaseline =
    typeof Symbol === "function" &&
    typeof Promise === "function" &&
    typeof Map === "function" &&
    typeof Set === "function" &&
    typeof Object.assign === "function" &&
    typeof Array.from === "function" &&
    typeof String.prototype.includes === "function";
  if (!supportsBaseline) {
    document.addEventListener("DOMContentLoaded", function () {
      document.body.style.cssText =
        "margin:0;font-family:sans-serif;background:#fff";
      document.body.innerHTML =
        '<div style="max-width:600px;margin:80px auto;padding:40px;text-align:center;' +
        'border:1px solid #e0e0e0;border-radius:8px;">' +
        '<h2 style="color:#cc0000">&#x26A0; Browser Not Supported</h2>' +
        "<p>This application requires a modern browser.</p>" +
        "<p>Please open this page in one of the following browsers:</p>" +
        "<p><strong>Chrome &bull; Firefox &bull; Edge &bull; Brave &bull; Safari &bull; Opera</strong></p>" +
        "</div>";
    });
    throw new Error("Legacy browser detected");
  }
})();
