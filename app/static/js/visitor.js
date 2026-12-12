// Per-visitor demo session (F51): each browser gets its own demo data on the live link.
// "Shared demo" on the dealer dashboard sets rb_shared=1 to use the shared demo instead.
(function () {
  try {
    var m = document.cookie.match(/(?:^|; )rb_visitor=([a-z0-9]+)/);
    var id = m ? m[1] : null;
    if (!id) {
      var a = new Uint8Array(12);
      (window.crypto || window.msCrypto).getRandomValues(a);
      id = Array.prototype.map.call(a, function (b) { return ("0" + b.toString(16)).slice(-2); }).join("");
    }
    document.cookie = "rb_visitor=" + id + "; path=/; max-age=1800; SameSite=Lax";
  } catch (e) { /* no cookies: the shared demo is used */ }
})();
