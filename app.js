const COLORS = {
  democrat: "#2563eb",
  republican: "#dc2626",
  third: "#16a34a",
  nodata: "#9ca3af",
  swing: "#f59e0b",
};

const COUNTY_GEOJSON_URL = "https://raw.githubusercontent.com/plotly/datasets/master/geojson-counties-fips.json";

const mapEl = document.getElementById("map");
const evChartEl = document.getElementById("ev-chart");
const yearSlider = document.getElementById("year-slider");
const yearLabel = document.getElementById("year-label");
const playBtn = document.getElementById("play-btn");
const swingToggle = document.getElementById("swing-toggle");
const stateViewBtn = document.getElementById("state-view-btn");
const timelineEl = document.getElementById("timeline");
const mapHintEl = document.getElementById("map-hint");
const dataNoteEl = document.getElementById("data-note");

const winnerNameEl = document.getElementById("winner-name");
const winnerPartyEl = document.getElementById("winner-party");
const winnerEvEl = document.getElementById("winner-ev");
const winnerPopEl = document.getElementById("winner-pop");

let dataset;
let years = [];
let yearIndex = 0;
let currentYear;
let currentStateCode = null;
let countyGeojson = null;
let playTimer = null;

init().catch((err) => {
  mapHintEl.textContent = "Failed to load election data.";
  console.error(err);
});

async function init() {
  dataset = await fetchJson("./public/data/elections_data.json");
  years = dataset.meta.years;
  yearIndex = Math.max(0, years.indexOf(2024));
  currentYear = years[yearIndex];

  setupControls();
  buildTimeline();
  setFooterNote();
  setYear(currentYear, { scrollTimeline: true });
}

function setupControls() {
  yearSlider.min = "0";
  yearSlider.max = String(years.length - 1);
  yearSlider.step = "1";
  yearSlider.value = String(yearIndex);

  yearSlider.addEventListener("input", (e) => {
    stopPlayback();
    const idx = Number(e.target.value);
    setYear(years[idx], { scrollTimeline: false });
  });

  playBtn.addEventListener("click", () => {
    if (playTimer) {
      stopPlayback();
    } else {
      startPlayback();
    }
  });

  swingToggle.addEventListener("change", () => {
    if (currentStateCode) {
      renderCountyMap(currentStateCode);
    } else {
      renderStateMap();
    }
  });

  stateViewBtn.addEventListener("click", () => {
    currentStateCode = null;
    stateViewBtn.hidden = true;
    renderStateMap();
    updateMapHint();
  });
}

function buildTimeline() {
  timelineEl.innerHTML = "";
  years.forEach((year) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = String(year);
    btn.dataset.year = String(year);
    btn.addEventListener("click", () => {
      stopPlayback();
      setYear(year, { scrollTimeline: true });
    });
    timelineEl.appendChild(btn);
  });
}

function setFooterNote() {
  const sourceNames = dataset.meta.sources.map((s) => s.name).join("; ");
  dataNoteEl.textContent = `Sources: ${sourceNames}. County mode available for 2000-2024 in this build.`;
}

function setYear(year, options = {}) {
  currentYear = year;
  yearIndex = years.indexOf(year);

  yearSlider.value = String(yearIndex);
  yearLabel.textContent = String(year);

  setActiveTimelineYear(year, options.scrollTimeline);

  if (currentStateCode && hasCountyDataForState(year, currentStateCode)) {
    renderCountyMap(currentStateCode);
  } else {
    if (currentStateCode && !hasCountyDataForState(year, currentStateCode)) {
      currentStateCode = null;
      stateViewBtn.hidden = true;
    }
    renderStateMap();
  }

  updateSidebar();
  updateMapHint();
}

function setActiveTimelineYear(year, scrollTimeline = false) {
  const buttons = timelineEl.querySelectorAll("button");
  buttons.forEach((btn) => {
    const active = Number(btn.dataset.year) === year;
    btn.classList.toggle("active", active);
    if (active && scrollTimeline) {
      btn.scrollIntoView({ inline: "center", block: "nearest", behavior: "smooth" });
    }
  });
}

function startPlayback() {
  playBtn.textContent = "Pause";
  playTimer = window.setInterval(() => {
    yearIndex = (yearIndex + 1) % years.length;
    setYear(years[yearIndex], { scrollTimeline: true });
  }, 1100);
}

function stopPlayback() {
  if (!playTimer) return;
  window.clearInterval(playTimer);
  playTimer = null;
  playBtn.textContent = "Play";
}

function getElection(year) {
  return dataset.elections[String(year)];
}

function hasCountyDataForState(year, stateCode) {
  const byYear = dataset.county_results[String(year)];
  return Boolean(byYear && byYear[stateCode] && byYear[stateCode].length > 0);
}

function renderStateMap() {
  const election = getElection(currentYear);
  if (!election) return;

  const buckets = {
    democrat: [],
    republican: [],
    third: [],
    nodata: [],
  };

  const hoverByCode = {};

  dataset.states.forEach((state) => {
    const rec = election.states[state.code];
    const category = rec?.winner_category || "nodata";
    buckets[category] = buckets[category] || [];
    buckets[category].push(state.code);
    hoverByCode[state.code] = buildStateHover(state, rec);
  });

  const traces = [];
  ["democrat", "republican", "third", "nodata"].forEach((category) => {
    const locations = buckets[category];
    if (!locations || !locations.length) return;
    traces.push({
      type: "choropleth",
      locationmode: "USA-states",
      locations,
      z: locations.map(() => 1),
      colorscale: [
        [0, COLORS[category]],
        [1, COLORS[category]],
      ],
      showscale: false,
      marker: {
        line: {
          color: "#ffffff",
          width: 0.8,
        },
      },
      customdata: locations.map((code) => [hoverByCode[code]]),
      hovertemplate: "%{customdata[0]}<extra></extra>",
      name: categoryLabel(category),
    });
  });

  if (swingToggle.checked) {
    const swingStates = Object.values(election.states)
      .filter((s) => s.swing)
      .map((s) => s.state_code);

    if (swingStates.length) {
      traces.push({
        type: "choropleth",
        locationmode: "USA-states",
        locations: swingStates,
        z: swingStates.map(() => 1),
        colorscale: [
          [0, "rgba(0,0,0,0)"],
          [1, "rgba(0,0,0,0)"],
        ],
        marker: {
          line: {
            color: COLORS.swing,
            width: 2.8,
          },
        },
        hoverinfo: "skip",
        showscale: false,
        name: "Swing state",
      });
    }
  }

  const layout = {
    dragmode: "pan",
    margin: { l: 0, r: 0, t: 0, b: 0 },
    paper_bgcolor: "rgba(0,0,0,0)",
    geo: {
      scope: "usa",
      projection: { type: "albers usa" },
      bgcolor: "rgba(0,0,0,0)",
      lakecolor: "rgba(0,0,0,0)",
      showlakes: false,
      subunitcolor: "#fff",
    },
    legend: {
      orientation: "h",
      y: -0.04,
      x: 0,
      bgcolor: "rgba(255,255,255,0.7)",
      borderwidth: 0,
    },
  };

  Plotly.react(mapEl, traces, layout, {
    displayModeBar: false,
    responsive: true,
    scrollZoom: true,
  });

  if (typeof mapEl.removeAllListeners === "function") {
    mapEl.removeAllListeners("plotly_click");
  }
  mapEl.on("plotly_click", handleStateClick);
}

async function renderCountyMap(stateCode) {
  const election = getElection(currentYear);
  const records = dataset.county_results[String(currentYear)]?.[stateCode] || [];

  if (!records.length) {
    currentStateCode = null;
    stateViewBtn.hidden = true;
    renderStateMap();
    updateMapHint();
    return;
  }

  currentStateCode = stateCode;
  stateViewBtn.hidden = false;

  if (!countyGeojson) {
    countyGeojson = await fetchJson(COUNTY_GEOJSON_URL);
  }

  const categories = {
    democrat: [],
    republican: [],
    third: [],
    nodata: [],
  };

  const hoverByFips = {};
  records.forEach((r) => {
    const cat = r.winner_category || "nodata";
    categories[cat].push(r.fips);
    hoverByFips[r.fips] = buildCountyHover(r);
  });

  const traces = [];
  ["democrat", "republican", "third", "nodata"].forEach((cat) => {
    const locations = categories[cat];
    if (!locations.length) return;
    traces.push({
      type: "choropleth",
      geojson: countyGeojson,
      featureidkey: "id",
      locations,
      z: locations.map(() => 1),
      colorscale: [
        [0, COLORS[cat]],
        [1, COLORS[cat]],
      ],
      showscale: false,
      marker: {
        line: {
          color: "#ffffff",
          width: 0.25,
        },
      },
      customdata: locations.map((fips) => [hoverByFips[fips]]),
      hovertemplate: "%{customdata[0]}<extra></extra>",
      name: categoryLabel(cat),
    });
  });

  const layout = {
    dragmode: "pan",
    margin: { l: 0, r: 0, t: 0, b: 0 },
    paper_bgcolor: "rgba(0,0,0,0)",
    geo: {
      scope: "usa",
      fitbounds: "locations",
      visible: false,
      bgcolor: "rgba(0,0,0,0)",
    },
    legend: {
      orientation: "h",
      y: -0.04,
      x: 0,
      bgcolor: "rgba(255,255,255,0.7)",
      borderwidth: 0,
    },
  };

  Plotly.react(mapEl, traces, layout, {
    displayModeBar: false,
    responsive: true,
    scrollZoom: true,
  });

  if (typeof mapEl.removeAllListeners === "function") {
    mapEl.removeAllListeners("plotly_click");
  }
}

function handleStateClick(event) {
  const code = event?.points?.[0]?.location;
  if (!code) return;

  if (hasCountyDataForState(currentYear, code) && currentYear >= 1960) {
    renderCountyMap(code);
    updateMapHint();
    return;
  }

  if (currentYear >= 1960) {
    const state = dataset.states.find((s) => s.code === code);
    mapHintEl.textContent = `County drill-down not available for ${state?.name || code} in ${currentYear} in this dataset.`;
  }
}

function updateSidebar() {
  const election = getElection(currentYear);
  const national = election?.national || {};

  winnerNameEl.textContent = national.winner || "N/A";
  winnerPartyEl.textContent = national.winner_party || "N/A";
  winnerEvEl.textContent = national.winner_electoral_votes != null ? formatNumber(national.winner_electoral_votes) : "N/A";
  winnerPopEl.textContent =
    national.winner_popular_pct != null ? `${national.winner_popular_pct.toFixed(2)}%` : "N/A";

  renderEvChart(national.ev_breakdown || []);
}

function renderEvChart(evBreakdown) {
  const rows = evBreakdown
    .filter((r) => (r.electoral_votes || 0) > 0)
    .sort((a, b) => b.electoral_votes - a.electoral_votes)
    .slice(0, 8)
    .reverse();

  if (!rows.length) {
    Plotly.react(
      evChartEl,
      [],
      {
        margin: { l: 8, r: 8, t: 8, b: 8 },
        xaxis: { visible: false },
        yaxis: { visible: false },
        annotations: [{ text: "No EV breakdown available", showarrow: false }],
      },
      { displayModeBar: false, responsive: true }
    );
    return;
  }

  const names = rows.map((r) => trimName(r.candidate));
  const evs = rows.map((r) => r.electoral_votes);
  const colors = rows.map((r) => COLORS[r.category] || COLORS.third);

  Plotly.react(
    evChartEl,
    [
      {
        type: "bar",
        orientation: "h",
        x: evs,
        y: names,
        marker: { color: colors },
        hovertemplate: "%{y}: %{x} EV<extra></extra>",
      },
    ],
    {
      margin: { l: 110, r: 12, t: 10, b: 28 },
      paper_bgcolor: "rgba(0,0,0,0)",
      plot_bgcolor: "rgba(0,0,0,0)",
      xaxis: {
        title: { text: "EV" },
        fixedrange: true,
        gridcolor: "#e6e2da",
      },
      yaxis: {
        fixedrange: true,
      },
      height: 240,
    },
    { displayModeBar: false, responsive: true }
  );
}

function updateMapHint() {
  if (currentStateCode) {
    const stateName = dataset.states.find((s) => s.code === currentStateCode)?.name || currentStateCode;
    mapHintEl.textContent = `${stateName} county view. Click “Back to States” to return.`;
    return;
  }

  const hasAnyCounty = Boolean(dataset.county_results[String(currentYear)]);
  if (currentYear >= 1960 && hasAnyCounty) {
    mapHintEl.textContent = "Click a state to zoom into county-level results where available.";
  } else if (currentYear >= 1960) {
    mapHintEl.textContent = "County-level data is unavailable for this year in the loaded dataset.";
  } else {
    mapHintEl.textContent = "Historical state map view (county drill-down starts in modern years).";
  }
}

function buildStateHover(state, rec) {
  if (!rec) {
    return `<b>${state.name}</b><br>No data for this year`;
  }

  const winner = rec.winner || "N/A";
  const party = rec.winner_party || "N/A";
  const ev = rec.electoral_votes_total != null ? formatNumber(rec.electoral_votes_total) : "N/A";
  const pop = rec.popular_winner_pct != null ? `${rec.popular_winner_pct.toFixed(2)}%` : "N/A";
  const margin = rec.popular_margin_pct != null ? `${rec.popular_margin_pct.toFixed(2)}%` : "N/A";

  return [
    `<b>${state.name}</b>`,
    `Winner: ${winner}`,
    `Party: ${party}`,
    `Electoral votes: ${ev}`,
    `Popular vote: ${pop}`,
    `Margin: ${margin}`,
  ].join("<br>");
}

function buildCountyHover(rec) {
  const pop = rec.winner_pct != null ? `${rec.winner_pct.toFixed(2)}%` : "N/A";
  const margin = rec.margin_pct != null ? `${rec.margin_pct.toFixed(2)}%` : "N/A";
  return [
    `<b>${rec.county}</b>`,
    `Winner: ${rec.winner}`,
    `Party: ${rec.winner_party || "N/A"}`,
    `Popular vote: ${pop}`,
    `Margin: ${margin}`,
    `Total votes: ${formatNumber(rec.total_votes)}`,
  ].join("<br>");
}

function categoryLabel(category) {
  if (category === "democrat") return "Democratic";
  if (category === "republican") return "Republican";
  if (category === "third") return "Third/Other";
  return "No data";
}

function formatNumber(value) {
  if (value == null || Number.isNaN(Number(value))) return "N/A";
  return Number(value).toLocaleString("en-US");
}

function trimName(name) {
  if (!name) return "Unknown";
  return name.length > 24 ? `${name.slice(0, 24)}…` : name;
}

async function fetchJson(url) {
  const response = await fetch(url);
  if (!response.ok) {
    throw new Error(`HTTP ${response.status} while fetching ${url}`);
  }
  return response.json();
}
