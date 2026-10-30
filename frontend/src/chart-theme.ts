import type { Layout } from "plotly.js";

// Plotly needs resolved colours rather than CSS custom properties.
export const CHART_COLORS = [
  "#155ddb",
  "#6655ae",
  "#856000",
  "#be3455",
  "#67758a",
  "#087c9c",
];
export const CHART_INK = "#141d2c";
export const CHART_REGIONS = {
  ramp: "rgba(133,96,0,0.07)",
  hold: "rgba(21,93,219,0.07)",
};

const font = {
  family: '"IBM Plex Sans Variable", "PingFang SC", system-ui, sans-serif',
  size: 12,
  color: "#5d6a7f",
};
const axis = {
  gridcolor: "#d7dfe9",
  linecolor: "#8995a7",
  tickfont: font,
  zeroline: false,
};

export const CHART_THEME: Partial<Layout> = {
  colorway: CHART_COLORS,
  paper_bgcolor: "rgba(0,0,0,0)",
  plot_bgcolor: "rgba(0,0,0,0)",
  font,
  xaxis: axis,
  yaxis: axis,
  hoverlabel: {
    bgcolor: "#ffffff",
    bordercolor: "#8995a7",
    font: { ...font, color: CHART_INK },
  },
  legend: {
    orientation: "h",
    x: 0,
    y: 1.02,
    yanchor: "bottom",
    font,
  },
};
