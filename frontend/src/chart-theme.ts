import type { Layout } from "plotly.js";

const font = {
  family: '"Geist", "PingFang SC", system-ui, sans-serif',
  size: 12,
  color: "#909099",
};
const axis = {
  gridcolor: "#313131",
  linecolor: "#53535b",
  tickfont: font,
  zeroline: false,
};

export const CHART_THEME: Partial<Layout> = {
  paper_bgcolor: "rgba(0,0,0,0)",
  plot_bgcolor: "rgba(0,0,0,0)",
  font,
  xaxis: axis,
  yaxis: axis,
  hoverlabel: {
    bgcolor: "#1f1f1f",
    bordercolor: "#53535b",
    font: { ...font, color: "#ededf0" },
  },
  legend: {
    orientation: "h",
    x: 0,
    y: 1.02,
    yanchor: "bottom",
    font,
  },
};
