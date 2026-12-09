"use client";

import { useEffect, useRef } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";

export type ElementRecord = Record<string, any> & { id: string; type: string };

const colors: Record<string, number> = {
  wall: 0x92a8b8,
  column: 0x31556d,
  slab: 0xc8d4dc,
  beam: 0x475569,
  duct: 0x0284c7,
  ductBypass: 0x10b981,
  clash_box: 0xef4444,
  door: 0xe88355,
  window: 0x49b9cf,
  part: 0x65b891,
  assembly: 0x65b891,
};

function addBox(
  group: THREE.Group,
  size: [number, number, number],
  position: [number, number, number],
  color: number,
  options?: {
    opacity?: number;
    transparent?: boolean;
    emissive?: number;
    edgeColor?: number;
    roughness?: number;
    metalness?: number;
  },
) {
  const geometry = new THREE.BoxGeometry(...size);
  const material = new THREE.MeshStandardMaterial({
    color,
    roughness: options?.roughness ?? 0.72,
    metalness: options?.metalness ?? 0.04,
    transparent: options?.transparent ?? false,
    opacity: options?.opacity ?? 1,
    emissive: options?.emissive ? new THREE.Color(options.emissive) : new THREE.Color(0x000000),
    emissiveIntensity: options?.emissive ? 0.45 : 0,
  });
  const mesh = new THREE.Mesh(geometry, material);
  mesh.position.set(...position);
  mesh.castShadow = !options?.transparent;
  mesh.receiveShadow = true;
  if (options?.edgeColor !== undefined) {
    const edges = new THREE.EdgesGeometry(geometry);
    const line = new THREE.LineSegments(edges, new THREE.LineBasicMaterial({ color: options.edgeColor }));
    mesh.add(line);
  }
  group.add(mesh);
  return mesh;
}

function makeModel(elements: ElementRecord[]) {
  const group = new THREE.Group();
  const pulseMaterials: THREE.MeshStandardMaterial[] = [];
  const byId = new Map(elements.map((element) => [element.id, element]));

  for (const element of elements) {
    const color = colors[element.type] ?? 0x8ca2af;
    if (element.type === "wall") {
      const a = element.start, b = element.end;
      const length = Math.hypot(b[0] - a[0], b[1] - a[1]);
      const mesh = addBox(
        group,
        [length, element.height, element.thickness],
        [(a[0] + b[0]) / 2, a[2] + element.height / 2, (a[1] + b[1]) / 2],
        color,
      );
      mesh.rotation.y = -Math.atan2(b[1] - a[1], b[0] - a[0]);
    } else if (element.type === "column") {
      addBox(
        group,
        [element.width, element.height, element.depth],
        [element.center[0], element.center[2] + element.height / 2, element.center[1]],
        color,
        { edgeColor: 0x1e3a4c },
      );
    } else if (element.type === "slab") {
      const xs = element.boundary.map((p: number[]) => p[0]);
      const zs = element.boundary.map((p: number[]) => p[1]);
      const minX = Math.min(...xs), maxX = Math.max(...xs), minZ = Math.min(...zs), maxZ = Math.max(...zs);
      addBox(
        group,
        [maxX - minX, element.thickness, maxZ - minZ],
        [(minX + maxX) / 2, element.elevation + element.thickness / 2, (minZ + maxZ) / 2],
        color,
        { opacity: 0.92, transparent: true },
      );
    } else if (element.type === "beam") {
      const a = element.start, b = element.end;
      const dx = b[0] - a[0], dz = b[1] - a[1];
      const length = Math.hypot(dx, dz);
      const zTop = element.elevation ?? a[2];
      const mesh = addBox(
        group,
        [length, element.height, element.width],
        [(a[0] + b[0]) / 2, zTop - element.height / 2, (a[1] + b[1]) / 2],
        colors.beam,
        { roughness: 0.65, metalness: 0.08, edgeColor: 0x263238 },
      );
      mesh.rotation.y = -Math.atan2(dz, dx);
    } else if (element.type === "duct") {
      const a = element.start, b = element.end;
      const dx = b[0] - a[0], dz = b[1] - a[1], dy = b[2] - a[2];
      const horiz = Math.hypot(dx, dz);
      const isBypass = Boolean(element.routing_role && element.routing_role !== "straight");
      const ductColor = isBypass ? colors.ductBypass : colors.duct;
      const edgeColor = isBypass ? 0x047857 : 0x0369a1;
      if (horiz <= 1e-4) {
        const riserLen = Math.max(Math.abs(dy), 10);
        const riserFootprint = Math.min(element.width, element.height);
        addBox(
          group,
          [riserFootprint, riserLen, element.width],
          [a[0], (a[2] + b[2]) / 2, a[1]],
          ductColor,
          { roughness: 0.35, metalness: 0.32, opacity: 0.92, transparent: true, edgeColor },
        );
      } else {
        const mesh = addBox(
          group,
          [horiz, element.height, element.width],
          [(a[0] + b[0]) / 2, (a[2] + b[2]) / 2, (a[1] + b[1]) / 2],
          ductColor,
          { roughness: 0.35, metalness: 0.32, opacity: 0.9, transparent: true, edgeColor },
        );
        mesh.rotation.y = -Math.atan2(dz, dx);
      }
    } else if (element.type === "clash_box") {
      const bmin = element.min, bmax = element.max;
      const sx = Math.max(bmax[0] - bmin[0] + 90, 220);
      const sy = Math.max(bmax[2] - bmin[2] + 90, 220);
      const sz = Math.max(bmax[1] - bmin[1] + 90, 220);
      const mesh = addBox(
        group,
        [sx, sy, sz],
        [(bmin[0] + bmax[0]) / 2, (bmin[2] + bmax[2]) / 2, (bmin[1] + bmax[1]) / 2],
        colors.clash_box,
        {
          transparent: true,
          opacity: 0.65,
          emissive: 0xdc2626,
          edgeColor: 0xff1f1f,
          roughness: 0.3,
        },
      );
      if (mesh.material instanceof THREE.MeshStandardMaterial) {
        pulseMaterials.push(mesh.material);
      }
    } else if (element.type === "door" || element.type === "window") {
      const host = byId.get(element.host_id);
      if (host) {
        const dx = host.end[0] - host.start[0], dz = host.end[1] - host.start[1];
        const length = Math.hypot(dx, dz);
        const x = host.start[0] + (dx / length) * (element.offset + element.width / 2);
        const z = host.start[1] + (dz / length) * (element.offset + element.width / 2);
        const mesh = addBox(
          group,
          [element.width, element.height, host.thickness * 1.08],
          [x, host.start[2] + element.bottom + element.height / 2, z],
          color,
        );
        mesh.rotation.y = -Math.atan2(dz, dx);
      }
    } else if (element.type === "part") {
      if (element.shape === "cylinder") {
        const [diameter, height] = element.size;
        const mesh = new THREE.Mesh(
          new THREE.CylinderGeometry(diameter / 2, diameter / 2, height, 48),
          new THREE.MeshStandardMaterial({ color }),
        );
        mesh.position.set(element.origin[0], element.origin[2] + height / 2, element.origin[1]);
        group.add(mesh);
      } else {
        const [width, depth, height] = element.size;
        addBox(
          group,
          [width, height, depth],
          [element.origin[0] + width / 2, element.origin[2] + height / 2, element.origin[1] + depth / 2],
          color,
        );
      }
    } else if (element.type === "polyline") {
      const points = element.points.map((p: number[]) => new THREE.Vector3(p[0], p[2] + 2, p[1]));
      if (element.closed) points.push(points[0].clone());
      group.add(
        new THREE.Line(
          new THREE.BufferGeometry().setFromPoints(points),
          new THREE.LineBasicMaterial({ color: 0x286b82 }),
        ),
      );
    }
  }
  return { group, pulseMaterials };
}

export default function ModelViewer({
  elements,
  badgeText,
  badgeTone = "neutral",
}: {
  elements: ElementRecord[];
  badgeText?: string;
  badgeTone?: "danger" | "success" | "neutral";
}) {
  const mount = useRef<HTMLDivElement>(null);
  const hasMep = elements.some((e) => e.type === "duct" || e.type === "beam");
  const hasClash = elements.some((e) => e.type === "clash_box");
  const hasBypass = elements.some((e) => e.type === "duct" && e.routing_role && e.routing_role !== "straight");

  useEffect(() => {
    if (!mount.current) return;
    const container = mount.current;
    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0xeff4f6);
    scene.fog = new THREE.Fog(0xeff4f6, 36000, 140000);
    const camera = new THREE.PerspectiveCamera(
      40,
      container.clientWidth / Math.max(container.clientHeight, 1),
      1,
      500000,
    );
    const renderer = new THREE.WebGLRenderer({ antialias: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.setSize(container.clientWidth, container.clientHeight);
    renderer.shadowMap.enabled = true;
    container.replaceChildren(renderer.domElement);

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;

    scene.add(new THREE.HemisphereLight(0xf8fdff, 0x64748b, 2.3));
    const sun = new THREE.DirectionalLight(0xffffff, 2.1);
    sun.position.set(14000, 24000, 11000);
    sun.castShadow = true;
    scene.add(sun);

    const { group: model, pulseMaterials } = makeModel(elements);
    scene.add(model);

    const bounds = new THREE.Box3().setFromObject(model);
    const size = bounds.isEmpty() ? new THREE.Vector3(1000, 1000, 1000) : bounds.getSize(new THREE.Vector3());
    const center = bounds.isEmpty() ? new THREE.Vector3() : bounds.getCenter(new THREE.Vector3());
    const radius = Math.max(size.length() / 2, 200);

    const grid = new THREE.GridHelper(radius * 4.5, 36, 0xb5c6ce, 0xd5e0e5);
    grid.position.set(center.x, bounds.isEmpty() ? -2 : bounds.min.y - 2, center.z);
    scene.add(grid);

    if (hasMep) {
      // Elevated front-isometric angle to clearly inspect beam-duct crossings and drop-bypass geometry
      camera.position.set(center.x + radius * 1.18, center.y + radius * 0.72, center.z + radius * 1.45);
    } else {
      camera.position.set(center.x + radius * 1.65, center.y + radius * 1.25, center.z + radius * 1.65);
    }
    camera.near = Math.max(radius / 1000, 0.1);
    camera.far = Math.max(radius * 100, 100000);
    camera.updateProjectionMatrix();
    controls.target.copy(center);
    controls.update();

    let frame = 0;
    const startTime = performance.now();
    const animate = () => {
      frame = requestAnimationFrame(animate);
      if (pulseMaterials.length > 0) {
        const t = (performance.now() - startTime) * 0.004;
        const opacity = 0.48 + 0.28 * (0.5 + 0.5 * Math.sin(t));
        for (const mat of pulseMaterials) {
          mat.opacity = opacity;
        }
      }
      controls.update();
      renderer.render(scene, camera);
    };
    animate();

    const observer = new ResizeObserver(() => {
      if (!container.clientWidth || !container.clientHeight) return;
      camera.aspect = container.clientWidth / container.clientHeight;
      camera.updateProjectionMatrix();
      renderer.setSize(container.clientWidth, container.clientHeight);
    });
    observer.observe(container);

    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
      controls.dispose();
      scene.traverse((object) => {
        if (object instanceof THREE.Mesh || object instanceof THREE.Line || object instanceof THREE.LineSegments) {
          object.geometry.dispose();
          const materials = Array.isArray(object.material) ? object.material : [object.material];
          materials.forEach((material) => material.dispose());
        }
      });
      renderer.dispose();
      container.replaceChildren();
    };
  }, [elements, hasMep]);

  return (
    <div className="model-viewer-wrap">
      <div className="model-viewer" ref={mount} aria-label="可旋转的三维模型预览" />
      {badgeText && <div className={`viewer-hud-badge ${badgeTone}`}>{badgeText}</div>}
      {hasMep && (
        <div className="viewer-legend">
          <span><i style={{ background: "#475569" }} />框架梁</span>
          <span><i style={{ background: "#0284c7" }} />主风管</span>
          {hasBypass && <span><i style={{ background: "#10b981" }} />翻弯避让段</span>}
          {hasClash && <span><i style={{ background: "#ef4444" }} />硬碰撞区</span>}
        </div>
      )}
    </div>
  );
}
