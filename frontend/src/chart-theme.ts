import type { Layout } from "plotly.js";

const font = {
  family: '"SFMono-Regular", Consolas, "PingFang SC", monospace',
  size: 10,
  color: "#909099",
};
const axis = {
  gridcolor: "#1b1b21",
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
    bgcolor: "#0d0d11",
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
