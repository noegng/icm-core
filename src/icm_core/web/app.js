"use strict";

const $ = id => document.getElementById(id);
const query = $("query"), budget = $("budget");
const presets = [...document.querySelectorAll("[data-example]")];
const translations = [...document.querySelectorAll("[data-fr]")].map(el => [el, el.textContent]);
const examples = [
  ["How should I use cursor pagination for long lists?", "Comment ajouter la pagination à notre API ?"],
  ["This test is flaky on CI.", "Ce test est flaky en CI."],
  ["Write the changelog then deploy to production.", "Rédige le changelog puis déploie en production."],
  ["What is the capital of France?", "Quelle est la capitale de la France ?"],
];

let french = navigator.language.startsWith("fr");
let info, last, error, busy = false, markdown = false;
const t = (en, fr) => french ? fr : en;
const number = n => n.toLocaleString(french ? "fr-FR" : "en-US");

function element(tag, text, cls) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}

const svgNS = "http://www.w3.org/2000/svg";
function icon(id) {
  const svg = document.createElementNS(svgNS, "svg");
  const use = document.createElementNS(svgNS, "use");
  use.setAttribute("href", "#" + id);
  svg.setAttribute("aria-hidden", "true");
  svg.append(use);
  return svg;
}

async function post(path, body) {
  const response = await fetch("/api/" + path, {
    method: "POST",
    credentials: "omit",
    headers: {"Content-Type": "application/json", "X-ICM-Session": location.hash.slice(1)},
    body: JSON.stringify(body),
  });
  if (!response.ok) throw new Error(String(response.status));
  return response.json();
}

function labels() {
  document.documentElement.lang = french ? "fr" : "en";
  for (const [el, en] of translations) el.textContent = t(en, el.dataset.fr);
  document.title = "ICM Core | " + document.querySelector("h1").textContent;
  $("language").lastElementChild.textContent = t("FR", "EN");
  $("language").title = t("Afficher en français", "Switch to English");
  $("language").setAttribute("aria-label", $("language").title);
  $("close-guide").setAttribute("aria-label", t("Close", "Fermer"));
  const light = document.documentElement.dataset.theme === "light";
  $("theme").replaceChildren(icon(light ? "moon" : "sun"));
  $("theme").title = light ? t("Use dark theme", "Passer au thème sombre") : t("Use light theme", "Passer au thème clair");
  $("theme").setAttribute("aria-label", $("theme").title);
  query.placeholder = t("How should I review a pull request?", "Comment relire une demande de fusion ?");
  budget.title = t("Maximum size of the context, including parent rules.",
    "Taille maximale du contexte, règles des dossiers parents comprises.");
  if (!info) return;
  $("name").textContent = info.example ? t("Example library", "Bibliothèque d’exemple") : info.library;
  $("short-name").textContent = info.example ? t("Demo", "Démo") : t("Library", "Dossier");
  $("about").textContent = info.example
    ? t("You’re trying the fictional team rules bundled with ICM Core. Edit a request or choose an example.",
        "Tu testes les règles fictives en anglais fournies avec ICM Core. Essaie une autre demande ou un exemple.")
    : t("This session reads the Markdown files in ", "Cette session lit les fichiers Markdown de ") + info.library + ".";
}

function validate() {
  const max = number(info.max_query);
  let issue = "";
  if (!query.value.trim()) issue = t("Enter a request to test.", "Écris une demande à tester.");
  else if (query.value.includes("\0")) issue = t("Remove null characters.", "Retire les caractères nuls.");
  else if ([...query.value].length > info.max_query) {
    issue = t("Shorten the request to " + max + " characters or fewer.", "Limite la demande à " + max + " caractères.");
  }
  query.setAttribute("aria-invalid", String(Boolean(issue)));
  budget.setAttribute("aria-invalid", String(!budget.validity.valid));
  if (!issue && !budget.validity.valid) {
    const limit = number(info.max_budget);
    issue = t("Use a whole number between 1 and " + limit + " tokens.",
      "Choisis un nombre entier entre 1 et " + limit + " tokens.");
  }
  $("invalid").hidden = !issue;
  $("invalid").textContent = issue;
  return !issue;
}

function edited() {
  if (!$("invalid").hidden) validate();
  error = null;
  render();
}

async function route(moveToResult = false) {
  if (busy || !info) return;
  if (!validate()) {
    $("request").querySelector('[aria-invalid="true"]').focus();
    return;
  }
  const input = {query: query.value, budget: budget.valueAsNumber};
  busy = true;
  last = error = null;
  render();
  try {
    last = {...input, result: await post("route", input)};
  } catch (e) {
    error = e;
  } finally {
    busy = false;
    render();
  }
  if (current() && moveToResult && matchMedia("(max-width: 52rem)").matches) {
    $("context").focus({preventScroll: true});
    $("context").scrollIntoView({block: "start"});
  }
}

// Never present or copy a previous answer as the result of a changed request.
function current() {
  return last && last.query === query.value && last.budget === budget.valueAsNumber ? last.result : null;
}

function setExample(index) {
  query.value = t(...examples[index]);
  route();
}

function reset() {
  budget.value = info.budget;
  query.value = "";
  query.removeAttribute("aria-invalid");
  budget.removeAttribute("aria-invalid");
  $("invalid").hidden = $("problem").hidden = true;
  last = error = null;
  markdown = false;
  $("why").open = false;
  if (info.example) setExample(0);
  else render();
}

function message(text, title = "") {
  const box = element("div", "", "empty");
  if (title) box.append(element("h3", title));
  box.append(element("p", text));
  $("output").replaceChildren(box);
}

function showError() {
  const reason = error.message === "403"
    ? t("Open the full local link printed in your terminal.", "Ouvre le lien local complet affiché dans le terminal.")
    : error.message === "503"
      ? t("The library changed or is unavailable. Check the files and restart the playground.",
          "La bibliothèque a changé ou est inaccessible. Vérifie les fichiers et redémarre l’interface.")
      : t("Check that icm-core ui is still running, then try again.",
          "Vérifie que la commande icm-core ui tourne encore, puis réessaie.");
  $("problem").hidden = false;
  $("problem").replaceChildren(element("span", reason));
  const retry = element("button", t("Retry", "Réessayer"), "outline");
  retry.onclick = () => info ? route() : start();
  $("problem").append(retry);
  message(t("No result available.", "Aucun résultat disponible."));
}

function render() {
  const result = current();
  $("context").setAttribute("aria-busy", String(busy));
  $("run").disabled = $("reset").disabled = busy || !info;
  $("run").querySelector("span").textContent = busy ? t("Running…", "Calcul…") : t("Run", "Tester");
  presets.forEach((button, i) => {
    button.disabled = busy;
    button.setAttribute("aria-pressed", String(examples[i].includes(query.value)));
  });
  $("preview").setAttribute("aria-pressed", String(!markdown));
  $("raw").setAttribute("aria-pressed", String(markdown));
  $("preview").disabled = $("raw").disabled = $("copy-context").disabled = !result?.contexte;
  $("copy-context").replaceChildren(icon("copy"), element("span", t("Copy", "Copier")));
  $("copy-message").hidden = $("notice").hidden = $("problem").hidden = true;
  $("why").hidden = $("usage").hidden = true;
  for (const id of ["trace", "reason", "total", "evidence", "status", "output"]) $(id).replaceChildren();

  if (error) return showError();
  if (busy) {
    $("status").textContent = t("Routing request…", "Recherche en cours…");
    $("output").append(element("div", "", "skeleton"));
    return;
  }
  if (!result) {
    $("reason").textContent = t("Matching sections and their parent rules will appear here.",
      "Les sections pertinentes et leurs règles parentes apparaîtront ici.");
    message(t("Run the request to preview the exact context.", "Teste ta demande pour voir le contexte exact."),
      t("Ready to route", "Prêt pour le test"));
    return;
  }

  const {tokens, budget: limit, token_counter: counter, hors_budget: skipped, contexte: context} = result;
  $("usage").hidden = false;
  $("usage-name").textContent = counter === "estimate"
    ? t("Estimated tokens", "Tokens estimés") : "Tokens (o200k)";
  $("numbers").textContent = number(tokens) + " / " + number(limit);
  $("meter").max = limit;
  $("meter").value = tokens;
  $("meter").setAttribute("aria-valuetext", $("numbers").textContent);
  const notices = [];
  if (skipped.length) {
    notices.push(t("Over budget. Increase the token budget to include more rules.",
      "Budget dépassé. Augmente le budget de tokens pour inclure plus de règles."));
    notices.push(skipped.join(", "));
  }
  if (result.blocked) {
    notices.push(t("A required rule is unavailable. The context was withheld.",
      "Une règle obligatoire est inaccessible. Le contexte est masqué."));
  } else if (result.incertain.length) {
    const unresolved = result.incertain.filter(item => context || item !== last.query.trim());
    if (unresolved.length) notices.push(t("Needs checking", "À vérifier"), ...unresolved);
  }
  if (notices.length) {
    $("notice").hidden = false;
    $("notice").replaceChildren(...notices.map(line => element("p", line)));
    if (skipped.length && limit < info.budget) {
      const restore = element("button", t("Retry with ", "Réessayer avec ") + number(info.budget) + " tokens", "outline");
      restore.onclick = () => { budget.value = info.budget; route(); };
      $("notice").append(restore);
    }
  }
  showPath(result);
  $("status").textContent = [$("total").textContent, ...notices, $("numbers").textContent + " tokens"].join(". ");
  if (!context) {
    if (skipped.length || result.blocked) {
      message(t("No context returned.", "Aucun contexte renvoyé."));
    } else {
      message(t("Try a more specific request or a phrase from your rules.",
        "Essaie une demande plus précise ou une expression de tes règles."),
        t("No rules included", "Aucune règle retenue"));
    }
  } else if (markdown || !result.sources?.length) {
    $("output").append(element("pre", context));
  } else {
    result.sources.forEach((source, i) => $("output").append(previewBlock(source, i)));
  }
}

// Treat the library as text, never as HTML. Only headings and inline code get
// visual emphasis. The Markdown view and clipboard keep the original string.
function describe(source) {
  const lines = source.text.split("\n");
  const fileLabel = "### " + source.path;
  let caption = source.path;
  if (lines[0] === fileLabel || lines[0].startsWith(fileLabel + " · ")) {
    caption = lines.shift().slice(4);
  }
  const heading = /^#{1,2}\s+(.+)$/.exec(lines[0]);
  if (heading) lines.shift();
  return {caption, title: heading?.[1] || source.path.split("/").pop(), body: lines.join("\n").trim()};
}

function previewBlock(source, index) {
  const {caption, title, body} = describe(source);
  const block = element("article");
  block.tabIndex = -1;
  block.id = "source-" + index;
  const label = element("div", "", "file");
  label.append(icon("paper"), element("span", caption));
  const content = element("p");
  body.split(/(\x60[^\x60\n]+\x60)/g).forEach((part, i) => {
    content.append(i % 2 ? element("code", part.slice(1, -1)) : part);
  });
  block.append(label, element("h3", title), content);
  return block;
}

function jump(index) {
  if (markdown) {
    markdown = false;
    render();
  }
  const block = $("source-" + index);
  block.focus({preventScroll: true});
  block.scrollIntoView({block: "nearest"});
}

// The connections follow the actual order and number of included blocks.
function showPath(result) {
  const sources = result.sources || [];
  const count = sources.filter(item => item.path !== item.id).length;
  const considered = result.explain?.sections_considered;
  if (considered !== undefined) {
    const unit = count === 1 ? " section" : " sections";
    $("total").textContent = t(count + " of " + considered + (considered === 1 ? " section" : " sections"),
      count + unit + " sur " + considered);
  }
  if (sources.length) {
    const tree = element("div", "", "tree");
    const graph = document.createElementNS(svgNS, "svg");
    graph.setAttribute("viewBox", "0 0 100 100");
    graph.setAttribute("preserveAspectRatio", "none");
    graph.setAttribute("aria-hidden", "true");
    tree.append(graph);
    sources.forEach((source, i) => {
      const parent = source.id === source.path;
      const y = 100 * (i + 0.5) / sources.length;
      const line = document.createElementNS(svgNS, "path");
      line.setAttribute("d", "M0 50 C46 50 42 " + y + " 100 " + y);
      line.setAttribute("vector-effect", "non-scaling-stroke");
      if (!parent) line.classList.add("match");
      graph.append(line);
      const button = element("button", "", parent ? "parent" : "match");
      const label = element("span", source.path, "filename");
      const tag = parent ? "Parent" : describe(source).title;
      button.title = t("Show in context", "Voir dans le contexte");
      button.append(icon("paper"), label, element("span", tag, "tag"));
      button.addEventListener("click", () => jump(i));
      tree.append(button);
    });
    $("trace").append(tree);
  }

  const clues = [...new Set(result.selection.flatMap(item => item.indices || []))];
  if (clues.length) {
    const matched = new Intl.ListFormat(french ? "fr" : "en").format(clues);
    $("reason").append(t("Matched ", "ICM a repéré "), element("strong", matched), ".");
  } else if (!result.contexte) {
    $("reason").textContent = t("No rules were included.", "Aucune règle incluse.");
  } else if (!sources.length) {
    $("reason").textContent = t("Command help returned directly.", "Aide sur les commandes renvoyée directement.");
  }
  if (sources.length > count && count) {
    $("reason").append(t(" Shared rules are included once per folder.",
      " Les règles communes de chaque dossier ne sont ajoutées qu’une fois."));
  }
  const clauses = result.explain?.clauses || [];
  $("why").hidden = !clauses.length;
  const included = new Set(sources.map(source => source.id));
  for (const clause of clauses) {
    const group = element("section");
    group.append(element("h3", clause.clause));
    if (clause.negated.length) {
      group.append(element("p", t("Excluded ", "ICM a exclu ") + clause.negated.join(", ")));
    }
    for (const candidate of clause.candidates) {
      const row = element("div", "", "candidate");
      const reason = included.has(candidate.id) ? t("Included", "Inclus")
        : result.hors_budget.includes(candidate.id) ? t("Over budget", "Hors budget")
        : verdict(candidate.verdict);
      row.append(element("code", candidate.id), element("span", reason));
      group.append(row);
    }
    $("evidence").append(group);
  }
}

function verdict(value) {
  const reasons = {
    "no strong clue": "Pas d’indice fort",
    "shared clues match a sibling heading": "Une autre section correspond mieux",
    "below the floor": "Score sous le seuil",
    "too far behind the best": "Score trop bas par rapport au premier",
    "not selected": "Non retenu",
  };
  if (value === "selected") return t("Ranked but not included", "Classé mais non inclus");
  return french && reasons[value] ? reasons[value] : value;
}

async function copyContext() {
  const result = current();
  if (!result?.contexte) return;
  try {
    await navigator.clipboard.writeText(result.contexte);
    if (current() !== result) return;
    $("copy-context").replaceChildren(icon("check"), element("span", t("Copied", "Copié")));
    $("status").textContent = t("Markdown copied.", "Markdown copié.");
  } catch {
    if (current() !== result) return;
    markdown = true;
    render();
    const selection = window.getSelection();
    selection.selectAllChildren($("output").firstElementChild);
    $("copy-message").hidden = false;
    $("copy-message").textContent = t("Clipboard unavailable. Copy the selected Markdown manually.",
      "Presse-papiers inaccessible. Copie le Markdown sélectionné manuellement.");
  }
}

async function start() {
  busy = true;
  error = null;
  render();
  try {
    info = await post("info", {});
    budget.max = info.max_budget;
    $("library").disabled = false;
    $("examples").hidden = !info.example;
    busy = false;
    labels();
    reset();
  } catch (e) {
    busy = false;
    error = e;
    render();
  }
}

$("request").onsubmit = e => { e.preventDefault(); route(true); };
$("request").oninput = edited;
$("request").onkeydown = event => {
  if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
    event.preventDefault();
    route(true);
  }
};
$("run").querySelector("kbd").textContent = /Mac/.test(navigator.platform) ? "⌘ ↵" : "Ctrl ↵";
$("reset").onclick = reset;
presets.forEach((button, index) => { button.onclick = () => setExample(index); });
$("library").onclick = () => $("guide").showModal();
$("close-guide").onclick = () => $("guide").close();
$("theme").onclick = () => {
  document.documentElement.dataset.theme = document.documentElement.dataset.theme === "light" ? "dark" : "light";
  labels();
};
$("language").onclick = () => {
  const index = info?.example && current() ? examples.findIndex(pair => pair.includes(query.value)) : -1;
  french = !french;
  labels();
  if (index >= 0) return setExample(index);
  if (!$("invalid").hidden) validate();
  render();
};
$("preview").onclick = () => { markdown = false; render(); };
$("raw").onclick = () => { markdown = true; render(); };
$("copy-context").onclick = copyContext;
labels();
start();
