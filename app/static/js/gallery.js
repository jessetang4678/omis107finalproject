// Photo viewer for the listing page: opens photos in a <dialog> on the same page
// instead of a new tab. Arrows (or the arrow keys) move through the gallery;
// Esc, the close button, or a click outside the photo closes it.
// Without JavaScript the gallery links still open the full-size photo.
(function () {
  "use strict";

  var dialog = document.getElementById("photo-viewer");
  if (!dialog || typeof dialog.showModal !== "function") return;

  var links = Array.prototype.slice.call(document.querySelectorAll("[data-gallery-photo]"));
  if (!links.length) return;

  // The cover and the first thumbnail point at the same photo, so list each photo once.
  var photos = [];
  links.forEach(function (link) {
    if (!photos.some(function (p) { return p.url === link.href; })) {
      photos.push({ url: link.href, alt: link.getAttribute("data-alt") || "" });
    }
  });

  var img = dialog.querySelector(".lightbox-photo");
  var count = dialog.querySelector(".lightbox-count");
  var prev = dialog.querySelector(".lightbox-prev");
  var next = dialog.querySelector(".lightbox-next");
  var single = photos.length < 2;
  prev.hidden = next.hidden = count.hidden = single;
  var current = 0;

  function show(index) {
    current = (index + photos.length) % photos.length; // wrap around at either end
    img.src = photos[current].url;
    img.alt = photos[current].alt;
    count.textContent = (current + 1) + " of " + photos.length;
  }

  links.forEach(function (link) {
    link.addEventListener("click", function (event) {
      event.preventDefault();
      show(photos.findIndex(function (p) { return p.url === link.href; }));
      dialog.showModal(); // Esc closes a modal dialog natively
    });
  });

  prev.addEventListener("click", function () { show(current - 1); });
  next.addEventListener("click", function () { show(current + 1); });
  dialog.querySelector(".lightbox-close").addEventListener("click", function () { dialog.close(); });

  // The dialog itself is the dark area around the photo; clicks inside the
  // photo or buttons land on their own elements instead.
  dialog.addEventListener("click", function (event) {
    if (event.target === dialog || event.target.classList.contains("lightbox-body")) dialog.close();
  });

  dialog.addEventListener("keydown", function (event) {
    if (single) return;
    if (event.key === "ArrowLeft") { event.preventDefault(); show(current - 1); }
    if (event.key === "ArrowRight") { event.preventDefault(); show(current + 1); }
  });

  // Don't keep showing the old photo for a moment next time it opens.
  dialog.addEventListener("close", function () { img.removeAttribute("src"); });
})();
