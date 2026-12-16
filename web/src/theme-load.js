// Colours come from ../seasonal-theme; style.css has fallbacks if it is missing.
import("./theme/theme.js").then((t) => t.install()).catch((e) => console.log("theme:", e.message));
