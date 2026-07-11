let cities = [];
let categories = [];
let companies = [];
let ws = null;
let isRunning = false;

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => document.querySelectorAll(sel);

async function init() {
    const [citiesRes, catsRes] = await Promise.all([
        fetch('/api/cities').then(r => r.json()),
        fetch('/api/categories').then(r => r.json()),
    ]);
    cities = citiesRes.cities;
    categories = catsRes.categories;

    const catSelect = $('#category');
    categories.forEach(c => {
        const opt = document.createElement('option');
        opt.value = c.id;
        opt.textContent = c.name;
        catSelect.appendChild(opt);
    });

    setupCityAutocomplete();
    setupEventListeners();
}

function setupCityAutocomplete() {
    const input = $('#city');
    const suggestions = $('#citySuggestions');

    input.addEventListener('input', () => {
        const val = input.value.toLowerCase().trim();
        if (val.length < 1) {
            suggestions.classList.remove('active');
            return;
        }
        const matches = cities.filter(c => c.toLowerCase().includes(val)).slice(0, 8);
        if (!matches.length) {
            suggestions.classList.remove('active');
            return;
        }
        suggestions.innerHTML = matches.map(c =>
            `<div data-city="${c}">${c}</div>`
        ).join('');
        suggestions.classList.add('active');
    });

    suggestions.addEventListener('click', (e) => {
        const city = e.target.dataset.city;
        if (city) {
            input.value = city;
            suggestions.classList.remove('active');
        }
    });

    document.addEventListener('click', (e) => {
        if (!e.target.closest('.input-wrap')) {
            suggestions.classList.remove('active');
        }
    });
}

function setupEventListeners() {
    $('#minRating').addEventListener('input', (e) => {
        $('#minRatingValue').textContent = e.target.value;
    });

    $('#startBtn').addEventListener('click', startScraping);
    $('#stopBtn').addEventListener('click', stopScraping);
    $('#filterInput').addEventListener('input', renderResults);
    $('#sortBy').addEventListener('change', renderResults);
    $('#exportJson').addEventListener('click', () => exportData('json'));
    $('#exportCsv').addEventListener('click', () => exportData('csv'));

    $('#modalClose').addEventListener('click', closeModal);
    $('.modal__backdrop').addEventListener('click', closeModal);
}

function getFormData() {
    return {
        city: $('#city').value.trim(),
        category: $('#category').value,
        custom_query: $('#customQuery').value.trim() || null,
        max_results: parseInt($('#maxResults').value) || 30,
        min_reviews: parseInt($('#minReviews').value) || 0,
        min_rating: parseFloat($('#minRating').value) || 0,
        require_phone: $('#requirePhone').checked,
        only_without_website: $('#onlyWithoutWebsite').checked,
        only_needs_website: $('#onlyNeedsWebsite').checked,
    };
}

function startScraping() {
    const data = getFormData();
    if (!data.city) {
        setStatus('error', 'Укажите город');
        return;
    }

    isRunning = true;
    companies = [];
    $('#startBtn').disabled = true;
    $('#stopBtn').disabled = false;
    $('#toolbar').style.display = 'none';
    $('#emptyState')?.remove();
    $('#results').innerHTML = '';
    setStatus('active', 'Подключение...');
    setProgress(0);
    updateStat(0);

    const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
    ws = new WebSocket(`${protocol}//${location.host}/ws/scrape`);

    ws.onopen = () => {
        ws.send(JSON.stringify(data));
        setStatus('active', 'Запуск парсера...');
    };

    ws.onmessage = (event) => {
        const msg = JSON.parse(event.data);

        if (msg.status === 'error') {
            setStatus('error', msg.message);
            finishScraping();
            return;
        }

        if (msg.status === 'complete') {
            companies = msg.companies || [];
            setStatus('done', msg.message);
            setProgress(100);
            updateStat(companies.length);
            renderResults();
            $('#toolbar').style.display = 'flex';
            finishScraping();
            return;
        }

        setStatus('active', msg.message);
        if (msg.total > 0) {
            setProgress((msg.current / msg.total) * 100);
        }
        updateStat(msg.companies_found || 0);

        if (msg.companies?.length) {
            companies = msg.companies;
            renderResults();
        }
    };

    ws.onerror = () => {
        setStatus('error', 'Ошибка соединения');
        finishScraping();
    };

    ws.onclose = () => {
        if (isRunning) finishScraping();
    };
}

function stopScraping() {
    if (ws) {
        ws.close();
        ws = null;
    }
    setStatus('error', 'Остановлено пользователем');
    finishScraping();
}

function finishScraping() {
    isRunning = false;
    $('#startBtn').disabled = false;
    $('#stopBtn').disabled = true;
}

function setStatus(type, text) {
    const bar = $('#statusBar');
    bar.className = 'status-bar ' + type;
    $('#statusText').textContent = text;
}

function setProgress(pct) {
    $('#progressFill').style.width = Math.min(100, pct) + '%';
}

function updateStat(n) {
    $('#statFound').textContent = n;
}

function getFilteredCompanies() {
    let list = [...companies];
    const filter = $('#filterInput').value.toLowerCase().trim();
    if (filter) {
        list = list.filter(c =>
            c.name.toLowerCase().includes(filter) ||
            c.address.toLowerCase().includes(filter) ||
            (c.categories || []).some(cat => cat.toLowerCase().includes(filter))
        );
    }

    const sort = $('#sortBy').value;
    list.sort((a, b) => {
        switch (sort) {
            case 'reviews': return (b.reviews_count || 0) - (a.reviews_count || 0);
            case 'rating': return (b.rating || 0) - (a.rating || 0);
            case 'name': return a.name.localeCompare(b.name, 'ru');
            default: return (b.needs_website_score || 0) - (a.needs_website_score || 0);
        }
    });
    return list;
}

function renderResults() {
    const list = getFilteredCompanies();
    const container = $('#results');

    if (!list.length) {
        container.innerHTML = `
            <div class="empty-state">
                <div class="empty-state__icon">
                    <svg width="64" height="64" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5">
                        <circle cx="12" cy="12" r="10"/><path d="M8 15s1.5-2 4-2 4 2 4 2"/><line x1="9" y1="9" x2="9.01" y2="9"/><line x1="15" y1="9" x2="15.01" y2="9"/>
                    </svg>
                </div>
                <h3>Ничего не найдено</h3>
                <p>Попробуйте другой город, категорию или ослабьте фильтры</p>
            </div>`;
        return;
    }

    container.innerHTML = `<div class="cards-grid">${list.map(renderCard).join('')}</div>`;

    container.querySelectorAll('.card').forEach((card, i) => {
        card.addEventListener('click', () => openModal(list[i]));
    });
}

function scoreClass(score) {
    if (score >= 70) return 'score-high';
    if (score >= 45) return 'score-mid';
    return 'score-low';
}

function renderCard(c) {
    const photo = c.main_photo
        ? `<img src="${c.main_photo}" alt="" loading="lazy" onerror="this.parentElement.innerHTML='<div class=\\'card__image-placeholder\\'>🏢</div>'">`
        : `<div class="card__image-placeholder">🏢</div>`;

    const cats = (c.categories || []).slice(0, 3)
        .map(cat => `<span class="cat-badge">${esc(cat)}</span>`).join('');

    return `
        <div class="card" data-id="${c.id}">
            <div class="card__image">
                ${photo}
                <span class="card__score ${scoreClass(c.needs_website_score)}">${c.needs_website_score}%</span>
            </div>
            <div class="card__body">
                <div class="card__name">${esc(c.name)}</div>
                <div class="card__address">${esc(c.address || c.city)}</div>
                <div class="card__meta">
                    ${c.phone ? `<span class="tag tag--phone">📞 ${esc(c.phone)}</span>` : ''}
                    ${c.rating ? `<span class="tag tag--rating">★ ${c.rating}</span>` : ''}
                    ${c.reviews_count ? `<span class="tag">💬 ${c.reviews_count}</span>` : ''}
                </div>
                <div class="card__categories">${cats}</div>
            </div>
            <div class="card__footer">
                <span class="no-website">✓ Без сайта</span>
                <a href="${esc(c.yandex_url)}" target="_blank" rel="noopener" onclick="event.stopPropagation()">Яндекс.Карты →</a>
            </div>
        </div>`;
}

function openModal(c) {
    const photos = (c.photos || []).map(p =>
        `<img src="${p.url}" alt="" loading="lazy">`
    ).join('');

    $('#modalBody').innerHTML = `
        <h2 style="margin-bottom:4px;font-size:1.2rem">${esc(c.name)}</h2>
        <p style="color:var(--text-muted);font-size:0.85rem;margin-bottom:16px">${esc(c.address)}</p>

        <div style="display:flex;gap:12px;margin-bottom:16px;flex-wrap:wrap">
            <span class="card__score ${scoreClass(c.needs_website_score)}" style="position:static">
                Потребность в сайте: ${c.needs_website_score}%
            </span>
            ${c.rating ? `<span class="tag tag--rating">★ ${c.rating} (${c.reviews_count} отзывов)</span>` : ''}
        </div>

        ${photos ? `<div class="modal-photos">${photos}</div>` : ''}

        ${c.phone ? detail('Телефон', `<a href="tel:${c.phone}" style="color:var(--success)">${esc(c.phone)}</a>`) : ''}
        ${(c.phones || []).length > 1 ? detail('Все телефоны', c.phones.map(p => esc(p)).join('<br>')) : ''}
        ${c.working_hours ? detail('Часы работы', esc(c.working_hours)) : ''}
        ${(c.categories || []).length ? detail('Категории', c.categories.map(cat => esc(cat)).join(', ')) : ''}
        ${c.description ? detail('Описание', esc(c.description)) : ''}
        ${(c.social_links || []).length ? detail('Соцсети', c.social_links.map(s => `<a href="${esc(s)}" target="_blank">${esc(s)}</a>`).join('<br>')) : ''}
        ${detail('Координаты', c.latitude ? `${c.latitude}, ${c.longitude}` : '—')}
        ${detail('Источник запроса', esc(c.query_source || '—'))}

        <div style="margin-top:20px;display:flex;gap:10px">
            <a href="${esc(c.yandex_url)}" target="_blank" class="btn btn--primary" style="text-decoration:none">
                Открыть на Яндекс.Картах
            </a>
        </div>
    `;
    $('#companyModal').classList.add('active');
}

function detail(label, value) {
    return `<div class="modal-detail"><div class="modal-detail__label">${label}</div><div class="modal-detail__value">${value}</div></div>`;
}

function closeModal() {
    $('#companyModal').classList.remove('active');
}

async function exportData(format) {
    const list = getFilteredCompanies();
    if (!list.length) return;

    const endpoint = format === 'json' ? '/api/export/json' : '/api/export/csv';
    const res = await fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(list),
    });

    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `companies_${$('#city').value}_${Date.now()}.${format}`;
    a.click();
    URL.revokeObjectURL(url);
}

function esc(str) {
    if (!str) return '';
    const d = document.createElement('div');
    d.textContent = str;
    return d.innerHTML;
}

document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeModal();
});

init();
