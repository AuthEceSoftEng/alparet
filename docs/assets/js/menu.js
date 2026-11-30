(function () {
  var button = document.querySelector(".bt-menu");
  var menu = document.querySelector(".menu");
  if (!button || !menu) { return; }
  button.addEventListener("click", function () {
    var open = menu.classList.toggle("open");
    button.setAttribute("aria-expanded", open ? "true" : "false");
  });
})();
