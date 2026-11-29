"use strict";

/*
 * OutsideTheBox Node Directory
 * Shared interface controls — development
 *
 * Presentation only. No administrator API operations.
 */

(function () {
  const root = document.documentElement;
  const themeButton = document.getElementById("adminThemeToggle");
  const menuButton = document.getElementById("adminMenuToggle");
  const navigation = document.getElementById("adminNavigation");

  const themeKey = "otb-node-theme";

  function applyTheme(theme) {
    const light = theme === "light";

    root.classList.toggle("light", light);
    root.classList.toggle("dark", !light);

    if (themeButton) {
      themeButton.textContent = light
        ? "☾ Dark mode"
        : "☀ Light mode";

      themeButton.setAttribute(
        "aria-label",
        light ? "Switch to dark mode" : "Switch to light mode"
      );
    }
  }

  let initialTheme = "dark";

  try {
    initialTheme = localStorage.getItem(themeKey) || "dark";
  } catch (error) {
    // Storage unavailable; use default dark theme.
  }

  applyTheme(initialTheme);

  if (themeButton) {
    themeButton.addEventListener("click", function () {
      const next = root.classList.contains("light")
        ? "dark"
        : "light";

      applyTheme(next);

      try {
        localStorage.setItem(themeKey, next);
      } catch (error) {
        // Theme remains active for the current page.
      }
    });
  }

  if (menuButton && navigation) {
    menuButton.addEventListener("click", function () {
      const open = navigation.classList.toggle("open");

      menuButton.setAttribute("aria-expanded", String(open));
      menuButton.setAttribute(
        "aria-label",
        open ? "Close navigation menu" : "Open navigation menu"
      );
    });
  }
})();
