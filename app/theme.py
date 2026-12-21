THEME = """
<style>
body{background:#f6f1e4;color:#1f2a24;font-family:Georgia,serif;max-width:1200px;margin:auto;padding:24px}
h1{font-size:2.2rem;border-bottom:6px double #1f5c46;padding-bottom:10px}
h2{color:#1f5c46;margin-top:36px}
a{display:inline-block;background:#1f5c46;color:#fff;padding:9px 16px;border-radius:4px;text-decoration:none}
table{display:block;overflow-x:auto;border-collapse:collapse;background:#fffdf7;box-shadow:0 2px 10px #0002}
th{background:#1f5c46;color:#fff;text-align:left}
th,td{padding:8px 12px;border:0;border-bottom:1px solid #d8cfb8;font-size:.9rem}
tr:hover td{background:#efe6cc}
#q{width:100%;box-sizing:border-box;padding:12px;margin:14px 0;border:2px solid #1f5c46;border-radius:4px;font-size:1rem}
</style>
<script>
const tables = document.querySelectorAll("table");
const list = tables[tables.length - 1];
const summary = tables[tables.length - 2];
const box = document.createElement("input");
box.id = "q";
box.placeholder = "Search order, payment or type (or click a type above)";
list.before(box);
function filter() {
  const q = box.value.toLowerCase();
  Array.from(list.rows).slice(1).forEach(r => {
    r.style.display = r.textContent.toLowerCase().includes(q) ? "" : "none";
  });
}
box.addEventListener("input", filter);
Array.from(summary.rows).slice(1).forEach(r => {
  r.style.cursor = "pointer";
  r.onclick = () => { box.value = r.cells[0].textContent.trim(); filter(); };
});
</script>
"""