
const tokenKey = "bookbot-local-admin-key";
let token = sessionStorage.getItem(tokenKey) || "";
let currentView = "dashboard";
const labels = {
  dashboard: "Umumiy",
  directions: "Yo'nalishlar",
  subjects: "Fanlar",
  books: "Kitoblar",
  programs: "Dasturlar",
  broadcast: "Broadcast",
};
const languages = {
  uz_latn: "O'zbekcha",
  ru: "Русский",
  en: "English",
};
const content = document.querySelector("#content");
const title = document.querySelector("#title");

const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
}[char]));

function notice(text) {
  const root = document.querySelector("#notice-root");
  root.innerHTML = `<div class="notice">${esc(text)}</div>`;
  setTimeout(() => root.replaceChildren(), 4500);
}

async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  if (options.body && !(options.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }

  const response = await fetch(path, { ...options, headers });
  const type = response.headers.get("content-type") || "";
  const body = type.includes("application/json") ? await response.json() : { error: await response.text() };

  if (!response.ok) {
    if (response.status === 401) {
      sessionStorage.removeItem(tokenKey);
      token = "";
      login();
    }
    throw new Error(body.error || `HTTP ${response.status}`);
  }

  return body;
}

function login() {
  const root = document.querySelector("#modal-root");
  root.innerHTML = `
    <div class="modal-bg">
      <form class="modal" id="login-form">
        <div class="modal-head"><h2>Local admin kaliti</h2></div>
        <p class="muted">Kalit server terminalida ko'rsatiladi. Kalit ushbu brauzer seansida saqlanadi.</p>
        <label>Maxfiy kalit<input name="key" type="password" autocomplete="current-password" required autofocus></label>
        <div class="modal-actions"><button type="submit">Kirish</button></div>
      </form>
    </div>
  `;

  root.querySelector("form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    token = String(form.get("key") || "");
    try {
      await api("/api/dashboard");
      sessionStorage.setItem(tokenKey, token);
      root.replaceChildren();
      await render();
    } catch (error) {
      token = "";
      notice(error.message);
    }
  });
}

function modal(titleText, bodyHtml, onSubmit) {
  const root = document.querySelector("#modal-root");
  root.innerHTML = `
    <div class="modal-bg">
      <form class="modal">
        <div class="modal-head">
          <h2>${esc(titleText)}</h2>
          <button type="button" class="secondary close">Yopish</button>
        </div>
        <div class="form-body">${bodyHtml}</div>
        <div class="modal-actions">
          <button type="button" class="secondary close">Bekor qilish</button>
          <button type="submit">Saqlash</button>
        </div>
      </form>
    </div>
  `;

  root.querySelectorAll(".close").forEach((button) => {
    button.onclick = () => root.replaceChildren();
  });

  root.querySelector("form").onsubmit = async (event) => {
    event.preventDefault();
    const submitButton = event.currentTarget.querySelector("button[type=submit]");
    submitButton.disabled = true;
    try {
      await onSubmit(new FormData(event.currentTarget));
      root.replaceChildren();
      await render();
      notice("O'zgarish saqlandi");
    } catch (error) {
      notice(error.message);
      submitButton.disabled = false;
    }
  };
}

async function categoryData(type) {
  return api(`/api/categories?type=${type}`);
}

function categoryOptions(items, selected) {
  return items
    .map((item) => `<option value="${item.id}" ${Number(selected) === item.id ? "selected" : ""}>${esc(item.translations.uz_latn || item.slug)}</option>`)
    .join("");
}

async function render() {
  if (!token) {
    login();
    return;
  }

  title.textContent = labels[currentView];
  document.querySelectorAll("nav button").forEach((button) => {
    button.classList.toggle("active", button.dataset.view === currentView);
  });

  try {
    if (currentView === "dashboard") return await renderDashboard();
    if (currentView === "directions" || currentView === "subjects") return await renderCategories(currentView);
    if (currentView === "books") return await renderBooks();
    if (currentView === "programs") return await renderPrograms();
    if (currentView === "broadcast") return renderBroadcast();
  } catch (error) {
    content.innerHTML = `<section class="panel"><p>${esc(error.message)}</p><button class="secondary" id="retry">Qayta yuklash</button></section>`;
    content.querySelector("#retry").onclick = render;
  }
}

async function renderDashboard() {
  const data = await api("/api/dashboard");
  const values = [
    ["Foydalanuvchilar", data.users],
    ["Yo'nalishlar", data.directions],
    ["Fanlar", data.subjects],
    ["Kitoblar", data.books],
    ["Kitob versiyalari", data.translations],
    ["Dasturlar", data.programs],
  ];

  content.innerHTML = `
    <div class="grid">
      ${values.map(([label, value]) => `
        <div class="card">
          <div class="metric-label">${esc(label)}</div>
          <div class="metric">${esc(value)}</div>
        </div>
      `).join("")}
    </div>
    <section class="panel">
      <h2>Mahalliy boshqaruv</h2>
      <p class="muted">Admin funksiyalar shu brauzer oynasida ishlaydi. Kitob yuklanganda Telegram bot API orqali fayl serverga yuboriladi.</p>
    </section>
  `;
}

async function renderCategories(view) {
  const type = view === "directions" ? "direction" : "subject";
  const items = await categoryData(type);
  const directions = type === "subject" ? await categoryData("direction") : [];

  const rows = items.map((item) => `
    <tr>
      <td>${esc(item.translations.uz_latn || item.slug)}</td>
      <td>${type === "subject" ? esc(directions.find((direction) => direction.id === item.parent_id)?.translations.uz_latn || "—") : "—"}</td>
      <td class="actions">
        <button class="secondary edit" data-id="${item.id}">Tahrirlash</button>
        <button class="danger delete" data-id="${item.id}">O'chirish</button>
      </td>
    </tr>
  `).join("");

  content.innerHTML = `
    <section class="panel">
      <div class="toolbar">
        <h2>${labels[view]}</h2>
        <button id="add">➕ Qo'shish</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr><th>Nomi</th><th>Yo'nalish</th><th>Amallar</th></tr>
          </thead>
          <tbody>
            ${rows || `<tr><td colspan="3" class="empty">Hozircha ma'lumot yo'q</td></tr>`}
          </tbody>
        </table>
      </div>
    </section>
  `;

  content.querySelector("#add").onclick = () => categoryForm(view, null, directions);
  content.querySelectorAll(".edit").forEach((button) => {
    button.onclick = () => categoryForm(view, items.find((item) => item.id === Number(button.dataset.id)), directions);
  });
  content.querySelectorAll(".delete").forEach((button) => {
    button.onclick = async () => {
      if (!confirm("Tanlangan bo'lim o'chirilsinmi?")) return;
      try {
        await api(`/api/categories/${button.dataset.id}`, { method: "DELETE" });
        await render();
        notice("O'chirildi");
      } catch (error) {
        notice(error.message);
      }
    };
  });
}

function categoryForm(view, item, directions) {
  const type = view === "directions" ? "direction" : "subject";
  const fields = `
    <label>Nomi<input name="name" required maxlength="255" value="${esc(item?.translations.uz_latn || "")}"></label>
    ${type === "subject" ? `<label>Yo'nalish<select name="parent_id" required>${categoryOptions(directions, item?.parent_id)}</select></label>` : ""}
  `;

  modal(item ? "Bo'limni tahrirlash" : `${labels[view]} qo'shish`, fields, async (data) => {
    const payload = { name: data.get("name"), type };
    if (type === "subject") {
      payload.parent_id = Number(data.get("parent_id"));
    }
    await api(item ? `/api/categories/${item.id}` : "/api/categories", {
      method: item ? "PATCH" : "POST",
      body: JSON.stringify(payload),
    });
  });
}

async function renderBooks() {
  const [books, subjects] = await Promise.all([api("/api/books"), categoryData("subject")]);

  const rows = books.map((book) => `
    <tr>
      <td>${esc(book.title)}</td>
      <td>${esc(book.category_name || "—")}</td>
      <td>${esc(languages[book.language_code] || book.language_code)}</td>
      <td>${esc(book.author || "—")}</td>
      <td class="actions">
        <button class="secondary edit" data-id="${book.id}">Tahrirlash</button>
        <button class="secondary publish" data-id="${book.id}">Kanalga</button>
        <button class="danger delete" data-id="${book.id}">O'chirish</button>
      </td>
    </tr>
  `).join("");

  content.innerHTML = `
    <section class="panel">
      <div class="toolbar">
        <h2>Kitoblar</h2>
        <button id="add">➕ Kitob qo'shish</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr><th>Nomi</th><th>Fan</th><th>Til</th><th>Muallif</th><th>Amallar</th></tr>
          </thead>
          <tbody>
            ${rows || `<tr><td colspan="5" class="empty">Hozircha kitob yo'q</td></tr>`}
          </tbody>
        </table>
      </div>
    </section>
  `;

  content.querySelector("#add").onclick = () => bookForm(null, subjects);
  content.querySelectorAll(".edit").forEach((button) => {
    button.onclick = () => bookForm(books.find((book) => book.id === Number(button.dataset.id)), subjects);
  });
  content.querySelectorAll(".delete").forEach((button) => {
    button.onclick = async () => {
      if (!confirm("Kitob versiyasi o'chirilsinmi?")) return;
      try {
        await api(`/api/books/${button.dataset.id}`, { method: "DELETE" });
        await render();
        notice("O'chirildi");
      } catch (error) {
        notice(error.message);
      }
    };
  });
  content.querySelectorAll(".publish").forEach((button) => {
    button.onclick = async () => {
      try {
        await api(`/api/books/${button.dataset.id}/publish`, { method: "POST" });
        notice("Kanalga yuborildi");
      } catch (error) {
        notice(error.message);
      }
    };
  });
}

function languageSelect(selected) {
  return Object.entries(languages)
    .map(([code, name]) => `<option value="${code}" ${code === selected ? "selected" : ""}>${esc(name)}</option>`)
    .join("");
}

function bookForm(book, subjects) {
  const form = `
    <label>Kitob nomi<input name="title" required maxlength="500" value="${esc(book?.title || "")}"></label>
    <label>Fan<select name="category_id" required>${categoryOptions(subjects, book?.category_id)}</select></label>
    <label>Kitob tili<select name="language_code" required>${languageSelect(book?.language_code || "uz_latn")}</select></label>
    <label>Muallif<input name="author" value="${esc(book?.author || "")}"></label>
    <label>Fayl yuklash<input name="file" type="file"></label>
    <label>Yoki fayl URL<input name="resource_url" type="url" value="${esc(book?.file_id ? "" : book?.channel_post_url || "")}" placeholder="https://..."></label>
    <p class="muted">Yangi kitob uchun fayl yoki URL dan bittasini kiriting. Mavjud kitob tahririda ikkalasi bo'sh bo'lsa, fayl o'zgarmaydi.</p>
  `;

  modal(book ? "Kitob ma'lumotlarini tahrirlash" : "Kitob qo'shish", form, async (data) => {
    const selectedFile = data.get("file");
    const resourceUrl = (data.get("resource_url") || "").trim();
    const payload = {
      title: data.get("title"),
      category_id: Number(data.get("category_id")),
      language_code: data.get("language_code"),
      author: data.get("author") || null,
    };

    if (selectedFile && selectedFile.size > 0) {
      const upload = await api("/api/books/upload", {
        method: "POST",
        body: (() => {
          const formData = new FormData();
          formData.append("file", selectedFile);
          return formData;
        })(),
      });
      payload.file_id = upload.file_id;
    } else if (resourceUrl) {
      payload.resource_url = resourceUrl;
    } else if (!book) {
      throw new Error("Yangi kitob uchun fayl yoki URL kerak");
    }

    await api(book ? `/api/books/${book.id}` : "/api/books", {
      method: book ? "PATCH" : "POST",
      body: JSON.stringify(payload),
    });
  });
}

async function renderPrograms() {
  const programs = await api("/api/programs");
  const rows = programs.map((program) => `
    <tr>
      <td>${esc(program.title)}</td>
      <td>${esc(program.description || "—")}</td>
      <td>${esc(program.links || "—")}</td>
      <td class="actions">
        <button class="secondary edit" data-id="${program.id}">Tahrirlash</button>
        <button class="danger delete" data-id="${program.id}">O'chirish</button>
      </td>
    </tr>
  `).join("");

  content.innerHTML = `
    <section class="panel">
      <div class="toolbar">
        <h2>Dasturlar</h2>
        <button id="add">➕ Dastur qo'shish</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr><th>Nomi</th><th>Ma'lumot</th><th>Havolalar</th><th>Amallar</th></tr>
          </thead>
          <tbody>
            ${rows || `<tr><td colspan="4" class="empty">Hozircha dastur yo'q</td></tr>`}
          </tbody>
        </table>
      </div>
    </section>
  `;

  content.querySelector("#add").onclick = () => programForm(null);
  content.querySelectorAll(".edit").forEach((button) => {
    button.onclick = () => programForm(programs.find((program) => program.id === Number(button.dataset.id)));
  });
  content.querySelectorAll(".delete").forEach((button) => {
    button.onclick = async () => {
      if (!confirm("Dastur o'chirilsinmi?")) return;
      try {
        await api(`/api/programs/${button.dataset.id}`, { method: "DELETE" });
        await render();
        notice("O'chirildi");
      } catch (error) {
        notice(error.message);
      }
    };
  });
}

function programForm(program) {
  const form = `
    <label>Dastur nomi<input name="title" required maxlength="255" value="${esc(program?.title || "")}"></label>
    <label>Qisqacha ma'lumot<textarea name="description">${esc(program?.description || "")}</textarea></label>
    <label>Qo'llanma<textarea name="guide">${esc(program?.guide || "")}</textarea></label>
    <label>Havolalar (har qatorda bittadan, nom | URL)<textarea name="links" placeholder="Rasmiy sayt | https://example.com">${esc(program?.links || "")}</textarea></label>
  `;

  modal(program ? "Dasturni tahrirlash" : "Dastur qo'shish", form, async (data) => {
    const payload = Object.fromEntries(["title", "description", "guide", "links"].map((key) => [key, data.get(key)]));
    await api(program ? `/api/programs/${program.id}` : "/api/programs", {
      method: program ? "PATCH" : "POST",
      body: JSON.stringify(payload),
    });
  });
}

function renderBroadcast() {
  content.innerHTML = `
    <section class="panel">
      <h2>📣 Barcha foydalanuvchilarga xabar</h2>
      <p class="muted">Adminlar oluvchilar ro'yxatidan chiqariladi. Botni bloklagan yoki hali /start bosmagan foydalanuvchilarga Telegram yetkazmaydi.</p>
      <label>Xabar<textarea id="broadcast-text" maxlength="4096" placeholder="Xabar matni (Telegram HTML formatini qo'llaydi)"></textarea></label>
      <button id="send">Yuborish</button>
      <div id="broadcast-result"></div>
    </section>
  `;

  content.querySelector("#send").onclick = async (event) => {
    const text = content.querySelector("#broadcast-text").value.trim();
    if (!text) {
      notice("Xabar matnini kiriting");
      return;
    }
    if (!confirm("Xabar barcha oddiy foydalanuvchilarga yuborilsinmi?")) return;

    event.currentTarget.disabled = true;
    try {
      const result = await api("/api/broadcast", {
        method: "POST",
        body: JSON.stringify({ text }),
      });
      content.querySelector("#broadcast-result").innerHTML = `
        <p>Yuborildi: <b>${result.sent}/${result.total}</b>; yetkazilmadi: <b>${Object.values(result.failures).reduce((sum, count) => sum + Number(count), 0)}</b></p>
        <pre>${esc(JSON.stringify(result.failures, null, 2))}</pre>
      `;
    } catch (error) {
      notice(error.message);
    } finally {
      event.currentTarget.disabled = false;
    }
  };
}

document.querySelector("#nav").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-view]");
  if (!button) return;
  currentView = button.dataset.view;
  render();
});

document.querySelector("#logout").onclick = () => {
  sessionStorage.removeItem(tokenKey);
  token = "";
  login();
};

if (!token) {
  login();
} else {
  render();
}
