# Vite distribution rollback marker

The prior Vite static shell was preserved before the Next.js command-center
export was mirrored into `ui/dist` for compatibility with an already-running
local panel process. Its original `index.html` was:

```html
<script type="module" crossorigin src="/assets/index-DlcwbGyj.js"></script>
<link rel="stylesheet" crossorigin href="/assets/index-CsPMkU4D.css">
<div id="root"></div>
```

The Vite source remains intact in this folder. The production command-center
source and canonical export are `../ui_next` and `../ui_next_dist`.
