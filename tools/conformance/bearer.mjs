// Loaded into the conformance suite's Node process (`node --import`) by tools/mcp_conformance.py: the suite has no
// way to send a header of its own, and Tureen's listener refuses every request without its token (401). This adds
// `Authorization: Bearer <token>` to each request to the listener's origin alone: those made by fetch, by the SDK's
// transport or by undici's `request`, through undici's global dispatcher, which all three use, and those made with
// `node:http`'s `request` (the header scenarios' raw requests). Nothing else in the request is changed: the `Host`
// and `Origin` a scenario sends, and the case of its headers, reach the listener as sent.
//
// TUREEN_CONFORMANCE_ORIGIN is the listener's origin (http://127.0.0.1:<port>), TUREEN_CONFORMANCE_TOKEN the test
// token, TUREEN_CONFORMANCE_SUITE the suite's own script, from which undici is found as the suite finds it.
import http from 'node:http';
import { createRequire } from 'node:module';

const origin = process.env.TUREEN_CONFORMANCE_ORIGIN;
const token = process.env.TUREEN_CONFORMANCE_TOKEN;
const require = createRequire(process.env.TUREEN_CONFORMANCE_SUITE);
const { Agent, setGlobalDispatcher } = require('undici');

// A request's headers, as undici may give them (an object, a flat list, or pairs), as a flat list.
function flat(headers) {
  if (headers == null) {
    return [];
  }
  if (Array.isArray(headers)) {
    return Array.isArray(headers[0]) ? headers.flat() : [...headers];
  }
  if (typeof headers[Symbol.iterator] === 'function') {
    return [...headers].flat();
  }
  return Object.entries(headers).flatMap(([name, value]) =>
    Array.isArray(value) ? value.flatMap((one) => [name, one]) : [name, value]
  );
}

function withToken(dispatch) {
  return (options, handler) => {
    if (String(options.origin).replace(/\/$/, '') !== origin) {
      return dispatch(options, handler);
    }
    const given = flat(options.headers);
    const headers = [];
    for (let at = 0; at < given.length; at += 2) {
      if (String(given[at]).toLowerCase() !== 'authorization') {
        headers.push(given[at], given[at + 1]);
      }
    }
    headers.push('authorization', `Bearer ${token}`);
    return dispatch({ ...options, headers }, handler);
  };
}

// `node:http`'s request with options naming the listener's host and port: the token among its headers.
function rawWithToken(request) {
  const listener = origin ? new URL(origin) : null;
  return function (first, ...rest) {
    if (
      first &&
      typeof first === 'object' &&
      !(first instanceof URL) &&
      (first.hostname ?? first.host) === listener.hostname &&
      String(first.port) === listener.port
    ) {
      const headers = { ...(first.headers ?? {}) };
      if (!Object.keys(headers).some((name) => name.toLowerCase() === 'authorization')) {
        headers.Authorization = `Bearer ${token}`;
      }
      return request.call(this, { ...first, headers }, ...rest);
    }
    return request.call(this, first, ...rest);
  };
}

if (origin && token) {
  setGlobalDispatcher(new Agent().compose(withToken));
  http.request = rawWithToken(http.request);
}
