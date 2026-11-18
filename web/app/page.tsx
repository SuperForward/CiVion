import Link from "next/link";
import { Button } from "@/components/ui/Button";
import { ArtCanvas, DashChart, DashLines, SeasonChart } from "@/components/landing/charts";
import { LandingEffects } from "@/components/landing/LandingEffects";
import { SceneLayer } from "@/components/landing/SceneLayer";
import "./landing.css";

const NICHES = [
  { name: "Цветы и подарки", text: "Пик к 14 февраля и 8 марта, провал летом. Подскажем, чем закрыть лето.", v: [38, 62, 100, 58, 44, 40, 30, 28, 46, 50, 48, 74], tag: "Смежная ниша: оформление мероприятий", dot: "var(--gain)" },
  { name: "Кафе и кофейни", text: "Спрос растёт с похолоданием и в декабре. Летом выручку держат веранда и холодные напитки.", v: [62, 58, 60, 56, 58, 64, 60, 58, 66, 74, 82, 100], tag: "Окно для повышения цены: октябрь", dot: "var(--gain)" },
  { name: "Ремонт и стройматериалы", text: "Сезон с апреля по сентябрь. При высокой ставке спрос на крупные заказы падает первым.", v: [30, 34, 52, 74, 92, 100, 96, 90, 78, 56, 40, 32], tag: "Риск: ставка выше 16%", dot: "var(--loss)" },
  { name: "Бытовые услуги", text: "Ровный спрос с пиками перед праздниками. Главный риск — рост зарплат мастеров.", v: [70, 66, 74, 72, 70, 64, 58, 60, 72, 74, 76, 96], tag: "Зарплаты в регионе: +11% за год", dot: "var(--cyan)" },
];

function Legend() {
  return (
    <div className="season-legend">
      <span>янв</span>
      <span>мар</span>
      <span>май</span>
      <span>июл</span>
      <span>сен</span>
      <span>ноя</span>
    </div>
  );
}

export default function Landing() {
  return (
    <div className="landing" data-theme="dark">
      <SceneLayer />

      <header className="top">
        <div className="top-in">
          <a className="logo" href="#hero" data-go>
            <i aria-hidden="true" />
            CiVion
          </a>
          <nav className="navg" aria-label="Разделы">
            <a className="l" href="#solutions" data-go>Решение</a>
            <a className="l" href="#features" data-go>Возможности</a>
            <a className="l" href="#niches" data-go>Ниши</a>
            <a className="l" href="#pricing" data-go>Тарифы</a>
            <Button variant="black" href="/login">Войти</Button>
          </nav>
        </div>
      </header>

      <main id="main">
        {/* 1. HERO */}
        <section className="ch hero" id="hero" data-scene="0">
          <div className="in">
            <div className="hero-l">
              <h1 className="h1">
                Будущее бизнеса.
                <br />
                Видно заранее.
              </h1>
              <p className="hero-tag">Консалтинг нового поколения.</p>
              <div className="cities" aria-label="Города">
                <span>Москва</span>
                <span>Санкт-Петербург</span>
                <span>Казань</span>
                <span>Екатеринбург</span>
              </div>
            </div>
            <div className="hero-r">
              <p className="lead">
                Считаем, как сезон, курс, ключевая ставка и налоги изменят вашу выручку, и говорим, что сделать заранее. В рублях и без терминов.
              </p>
              <div className="acts">
                <Button variant="white" href="/register">Начать</Button>
                <Button variant="dark" href="#solutions" data-go>Подробнее</Button>
              </div>
            </div>
          </div>
        </section>

        {/* 2. SOLUTIONS */}
        <section className="ch sol" id="solutions" data-scene="0">
          <div className="in">
            <div className="sol-card rv">
              <div className="sol-head">
                <div className="l">
                  <div className="eyebrow">Решение</div>
                  <h2 className="h2">Весь бизнес на одном экране.</h2>
                  <div className="acts">
                    <Button variant="white" href="/register">Начать</Button>
                    <Button variant="ghost" href="#features" data-go>Смотреть демо</Button>
                  </div>
                </div>
                <p className="lead">
                  Прогноз выручки, риски и налоги собираются автоматически из официальных данных и ваших файлов. Вы видите, что будет через 1, 3, 6 и 12 месяцев.
                </p>
              </div>

              <DashLines>
                <div className="dash" role="img" aria-label="Пример экрана приложения CiVion: прогноз выручки, риск-скор, экономия на налогах и факторы риска">
                  <aside className="d-side">
                    <div className="d-logo">CiVion</div>
                    <div className="d-nav on"><b />Обзор</div>
                    <div className="d-nav"><b />Прогноз</div>
                    <div className="d-nav"><b />Риски</div>
                    <div className="d-nav"><b />Ниши <span className="new">Новое</span></div>
                    <div className="d-nav"><b />Налоги</div>
                    <div className="d-nav"><b />Данные</div>
                  </aside>
                  <div className="d-main">
                    <div className="d-top">
                      <div>
                        <div className="d-crumb">Цветочный магазин · Казань</div>
                        <div className="d-title">Обзор</div>
                      </div>
                      <div className="d-search">⌕ Поиск</div>
                    </div>
                    <div className="d-grid">
                      <div className="d-card">
                        <div className="d-row">
                          <div className="d-h">Выручка в месяц, прогноз</div>
                          <div className="chips"><span>1М</span><span>3М</span><span className="on">6М</span><span>1Г</span></div>
                        </div>
                        <div className="d-big">1 248 300 ₽<small>+8,4%</small></div>
                        <DashChart />
                      </div>
                      <div className="d-stack">
                        <div className="d-card">
                          <div className="d-h">Риск-скор бизнеса</div>
                          <div className="score"><b>34</b><span>из 100 · умеренный</span></div>
                          <div className="meter"><i /></div>
                        </div>
                        <div className="d-card">
                          <div className="d-h">Можно сэкономить на налогах</div>
                          <div className="save">−184 000 ₽ <span style={{ fontSize: 14, color: "rgba(255,255,255,.62)" }}>в год</span></div>
                          <span className="d-btn">Сравнить режимы</span>
                        </div>
                      </div>
                    </div>
                    <div className="d-card">
                      <div className="d-h">Что влияет на маржу в ближайший квартал</div>
                      <div className="factors">
                        <div className="factor"><span className="n">Курс юаня</span><span className="v loss">+8%</span><span className="s">закупка дороже на 54 000 ₽</span></div>
                        <div className="factor"><span className="n">Сезон</span><span className="v loss">−35%</span><span className="s">спрос после 8 марта</span></div>
                        <div className="factor"><span className="n">Ключевая ставка</span><span className="v loss">16%</span><span className="s">кредит +18 000 ₽ в год</span></div>
                        <div className="factor"><span className="n">Спрос в нише</span><span className="v gain">+6%</span><span className="s">свадьбы и мероприятия</span></div>
                      </div>
                    </div>
                  </div>
                </div>
              </DashLines>
            </div>
          </div>
        </section>

        {/* 3. SOURCES */}
        <section className="ch src" id="sources" data-scene="1">
          <div className="in center">
            <div className="eyebrow">Источники данных</div>
            <h2 className="h2" style={{ maxWidth: "16ch" }}>Работаем только на официальных данных.</h2>
          </div>
          <div className="in">
            <div className="tiles">
              {[
                ["ФНС", "43 формы"], ["ЦБ РФ", "ставка, курсы"], ["Росстат", "цены, зарплаты"], ["СберИндекс", "расходы"],
                ["Мосбиржа", "нефть, валюта"], ["ЕМИСС", "регионы"], ["Работа России", "вакансии"], ["Новости", "6 лент"],
              ].map(([n, s]) => (
                <div className="tile rv" key={n}>
                  <div>{n}<small>{s}</small></div>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* 4. FEATURES */}
        <section className="ch solid feat" id="features" data-scene="1">
          <div className="in center">
            <div className="eyebrow">Возможности</div>
            <h2 className="h2">Видеть наперёд — это просто.</h2>
            <p className="lead" style={{ maxWidth: 600, color: "var(--ink-soft)" }}>Три вещи, которые раньше делали дорогие консультанты, теперь считаются сами.</p>
          </div>
          <div className="in">
            <div className="cards3">
              <article className="fcard rv"><ArtCanvas kind="globe" /><h3>Прогноз спроса</h3><p>Сколько вы заработаете в каждом месяце года.</p></article>
              <article className="fcard rv"><ArtCanvas kind="bubble" /><h3>Риски заранее</h3><p>Курс, ставка и сезон в рублях, а не в процентах.</p></article>
              <article className="fcard rv"><ArtCanvas kind="wave" /><h3>Налоги без переплат</h3><p>Какой режим и форма выгоднее при вашем обороте.</p></article>
            </div>
          </div>
        </section>

        {/* 5. KEY FEATURES */}
        <section className="ch solid kf" id="how" data-scene="2">
          <div className="in">
            <div className="kf-head">
              <div className="l"><div className="eyebrow">Как это работает</div><h2 className="h2">Три шага до решения</h2></div>
              <p className="lead">От ваших данных до конкретного действия с суммой в рублях.</p>
            </div>
            <div className="krow rv">
              <div className="ktext"><div className="eyebrow">Шаг 1</div><h3 className="h2">Собираем данные за вас.</h3><p>ФНС, ЦБ, Росстат, СберИндекс и новости обновляются каждый день. Вы загружаете только свои продажи.</p>
                <div><Button variant="black" href="/register">Начать</Button></div></div>
              <div className="kimg"><ArtCanvas kind="wave2" /><span aria-hidden="true">01</span></div>
            </div>
            <div className="krow rev rv">
              <div className="ktext"><div className="eyebrow">Шаг 2</div><h3 className="h2">Считаем 14 моделями сразу.</h3><p>Ансамбль моделей ошибается на 43% меньше популярного Prophet. Каждая цифра идёт с честным интервалом.</p>
                <div><Button variant="black" href="/register">Начать</Button></div></div>
              <div className="kimg"><ArtCanvas kind="globe2" /><span aria-hidden="true">02</span></div>
            </div>
            <div className="krow rv">
              <div className="ktext"><div className="eyebrow">Шаг 3</div><h3 className="h2">Даём план в рублях.</h3><p>Что сделать, когда и сколько это сохранит. Без графиков, в которых надо разбираться.</p>
                <div><Button variant="black" href="/register">Начать</Button></div></div>
              <div className="kimg"><ArtCanvas kind="bubble2" /><span aria-hidden="true">03</span></div>
            </div>
          </div>
        </section>

        {/* 6. NICHES */}
        <section className="ch svc" id="niches" data-scene="2">
          <div className="in">
            <div className="svc-l">
              <div className="eyebrow">Ниши</div>
              <h2 className="h2">Под любую нишу и любой сезон.</h2>
              <p className="lead">Ниши не заданы списком: опишите бизнес своими словами, CiVion найдёт его код ОКВЭД и похожие ниши.</p>
            </div>
            <div className="svc-r">
              {NICHES.map((n) => (
                <article className="ncard rv" key={n.name}>
                  <h3>{n.name}</h3>
                  <p>{n.text}</p>
                  <div><SeasonChart values={n.v} /><Legend /></div>
                  <span className="ntag"><i style={{ background: n.dot }} />{n.tag}</span>
                </article>
              ))}
            </div>
          </div>
        </section>

        {/* 7. BENEFITS */}
        <section className="ch ben" id="benefits" data-scene="2">
          <div className="in">
            <div className="ben-l">
              <div className="eyebrow">Результат</div>
              <h2 className="h2">Понятно. Честно. Вовремя.<br />Добро пожаловать в CiVion.</h2>
            </div>
            <div className="ben-r">
              <div className="bcard white rv"><b>−184 000 ₽</b><span>Экономия на налогах в год<small>пример: ООО на УСН 15% → ИП на патенте</small></span></div>
              <div className="bcard rv"><b>+12%</b><span>Маржа после пересмотра закупок<small>пример: закупка до роста юаня</small></span></div>
              <div className="bcard rv"><b>−43%</b><span>Ошибка прогноза против Prophet<small>ансамбль из 14 моделей</small></span></div>
              <div className="bcard rv"><b>24 ч</b><span>Между обновлениями данных<small>ставки, курсы, отчёты ФНС</small></span></div>
            </div>
          </div>
        </section>

        {/* 8. EXAMPLES */}
        <section className="ch solid ex" id="examples" data-scene="3">
          <div className="in center">
            <div className="eyebrow">Примеры уведомлений</div>
            <h2 className="h2">Как CiVion говорит с вами.</h2>
          </div>
          <div className="in">
            <div className="cards3b">
              <article className="xcard rv">
                <div className="xwho"><i style={{ background: "rgba(255,138,122,.16)", color: "var(--loss)" }} aria-hidden="true">↓</i><div><h3>Сезон</h3><p>Цветы · Казань</p></div></div>
                <blockquote>«После 8 марта спрос упадёт на 35%. Это <strong>−120 000 ₽</strong> в апреле. Запустите подписку на букеты для офисов до конца марта.»</blockquote>
              </article>
              <article className="xcard rv">
                <div className="xwho"><i style={{ background: "rgba(169,211,239,.16)", color: "var(--cyan)" }} aria-hidden="true">¥</i><div><h3>Курс</h3><p>Импорт · Москва</p></div></div>
                <blockquote>«Юань вырастет на 8% за квартал. Закупка подорожает на <strong>54 000 ₽</strong>. Купите упаковку сейчас, пока курс ниже прогноза.»</blockquote>
              </article>
              <article className="xcard rv">
                <div className="xwho"><i style={{ background: "rgba(74,222,128,.16)", color: "var(--gain)" }} aria-hidden="true">₽</i><div><h3>Налоги</h3><p>Услуги · Екатеринбург</p></div></div>
                <blockquote>«При вашем обороте патент выгоднее упрощёнки. Экономия <strong>184 000 ₽</strong> в год. Расчёт займёт две минуты.»</blockquote>
              </article>
            </div>
          </div>
        </section>

        {/* 9. PRICING */}
        <section className="ch solid pr" id="pricing" data-scene="3">
          <div className="in center">
            <div className="eyebrow">Тарифы</div>
            <h2 className="h2">Тариф под любой масштаб.</h2>
          </div>
          <div className="in">
            <div className="pcards">
              <article className="pcard rv">
                <h3>Старт</h3><p>Для одной точки и первого знакомства.</p>
                <div className="price">990 ₽<small>/мес</small></div>
                <ul><li>1 бизнес, 1 город</li><li>Прогноз на 3 месяца</li><li>Риски и сезонность</li><li>Уведомления в Telegram</li></ul>
                <Button variant="black" href="/register">Начать</Button>
              </article>
              <article className="pcard hot rv">
                <h3>Бизнес</h3><p>Для растущей компании с закупками.</p>
                <div className="price">2 490 ₽<small>/мес</small></div>
                <hr />
                <ul><li>До 3 точек</li><li>Прогноз на 12 месяцев</li><li>Налоговый калькулятор</li><li>Подбор смежных ниш</li></ul>
                <Button variant="white" href="/register">Выбрать</Button>
              </article>
              <article className="pcard rv">
                <h3>Сеть</h3><p>Для сетей и нескольких регионов.</p>
                <div className="price">5 990 ₽<small>/мес</small></div>
                <ul><li>Без ограничения точек</li><li>Сравнение городов</li><li>Отчёт для банка и инвестора</li><li>Персональная настройка</li></ul>
                <Button variant="black" href="#start" data-go>Связаться</Button>
              </article>
            </div>
          </div>
        </section>

        {/* 10. CTA + FOOTER */}
        <section className="ch cta" id="start" data-scene="3">
          <div className="cta-top">
            <div className="in">
              <h2>
                Растите вместе с CiVion.
                <br />
                Начните сегодня.
              </h2>
              <div className="acts">
                <Button variant="black" size="lg" href="/login" id="enterApp">Перейти в приложение</Button>
                <Button variant="ghost" size="lg" href="#solutions" data-go>Подробнее</Button>
              </div>
            </div>
          </div>
          <footer className="foot">
            <div className="in">
              <div className="foot-brand">
                <div className="logo"><i aria-hidden="true" />CiVion</div>
                <p>hello@civion.ru</p>
              </div>
              <div className="foot-cols">
                <div className="foot-col"><h3>Меню</h3><a href="#solutions" data-go>Решение</a><a href="#features" data-go>Возможности</a><a href="#niches" data-go>Ниши</a><a href="#pricing" data-go>Тарифы</a></div>
                <div className="foot-col"><h3>Связь</h3><a href="#start" data-go>Telegram</a><a href="#start" data-go>ВКонтакте</a><a href="#start" data-go>Почта</a><Link href="/privacy" prefetch={false}>Конфиденциальность</Link></div>
              </div>
              <p className="foot-note">© 2026 CiVion. Цифры в примерах и тарифы условные.</p>
            </div>
          </footer>
        </section>
      </main>

      <LandingEffects />
    </div>
  );
}
