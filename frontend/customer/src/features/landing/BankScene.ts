import { MathUtils, Matrix4, PerspectiveCamera } from "three";

// All four photographs share a 1672 × 941 pixel grid.
// Use CSS planes with a Three camera so the same geometry works without WebGL.
const W = 1672, H = 941, doorX = 835, doorY = 518;
const smooth = MathUtils.smoothstep;
const clamp = MathUtils.clamp;
const threshold = .60;
const halfDoor = 254, halfHeight = 328;

export function createBankScene(host: HTMLElement) {
  const camera = new PerspectiveCamera();
  const viewport = new Matrix4();
  const projection = new Matrix4();
  const result = new Matrix4();
  let width = 0, height = 0, cover = 1, mobile = false;
  const setCamera = (x: number, y: number, z: number) => {
    camera.position.set(x, y, z);
    camera.updateMatrixWorld();
    projection.multiplyMatrices(viewport, camera.projectionMatrix).multiply(camera.matrixWorldInverse);
  };

  function plane(className: string, clip?: string) {
    const element = document.createElement("div");
    element.className = "la-plane " + className;
    if (clip) element.style.clipPath = "polygon(" + clip + ")";
    host.appendChild(element);
    return element;
  }

  function render(element: HTMLElement, model: Matrix4) {
    const e = result.multiplyMatrices(projection, model).elements;
    // Preserve perspective division, but composite the planes in DOM order.
    e[2] = e[6] = e[14] = 0;
    e[10] = 1;
    element.style.transform = "matrix3d(" + e.join(",") + ")";
  }

  // Project the hall onto a wall and floor. The change in depth begins at
  // the foot of the desk, keeping the receptionist and her desk together.
  const hall = plane("la-room");
  const floor = plane("la-room", "0 665px,100% 665px,100% 100%,0 100%");
  const desk = plane("la-reception");
  const hallModel = new Matrix4().set(
    1,0,0,-867, 0,-1,0,434, 0,0,1,-900, 0,0,0,1,
  );
  // Rays through the floor converge at the horizon, y=434.
  const floorModel = hallModel.clone();
  floorModel.elements[7] = 1 / (666 - 434);
  floorModel.elements[15] = -434 / (666 - 434);
  const deskModel = new Matrix4().set(
    1,0,0,-1088, 0,-1,0,253, 0,0,1,-900, 0,0,0,1,
  );

  // Cut the actual bronze panels out of the exterior. Each rotates about
  // its outside edge, preserving the photographed handles and reflections.
  const leaves = [-1, 1].map(sign => {
    const element = plane("la-leaf");
    const left = sign < 0 ? -halfDoor : 0;
    element.style.width = halfDoor + "px";
    element.style.height = 2 * halfHeight + "px";
    element.style.backgroundPosition = -(doorX + left) + "px " + (halfHeight - doorY) + "px";
    return {
      sign, element,
      hinge: new Matrix4().makeTranslation(sign * halfDoor, halfHeight, 0),
      local: new Matrix4().makeScale(1, -1, 1).setPosition(sign < 0 ? 0 : -halfDoor, 0, 0),
    };
  });
  const l = doorX - halfDoor, r = doorX + halfDoor;
  const t = doorY - halfHeight, b = doorY + halfHeight;
  const aperture = [ [l,t], [l,b], [r,b], [r,t], [l,t] ].map(([x,y]) => x + "px " + y + "px").join(",");
  const facade = plane("la-facade", "evenodd,0 0,100% 0,100% 100%,0 100%,0 0," + aperture + ",0 0");
  const outside = new Matrix4().set(1,0,0,-doorX, 0,-1,0,doorY, 0,0,1,0, 0,0,0,1);
  // The roof is a second cut of the same street view, ahead of the title.
  const street = plane("la-street");
  const roof = plane("la-street la-roof",
    "0 415px,323px 415px,836px 293px,1350px 415px,100% 415px,100% 100%,0 100%");
  const streetModel = new Matrix4().set(1,0,0,-839, 0,-1,0,791, 0,0,1,0, 0,0,0,1);
  const turn = new Matrix4(), model = new Matrix4();

  function resize() {
    width = host.clientWidth;
    height = host.clientHeight;
    if (!width || !height) return;
    mobile = host.clientHeight < host.parentElement.clientHeight;
    cover = Math.max(width / W, height / H);
    camera.fov = MathUtils.radToDeg(2 * Math.atan(height / (1800 * cover)));
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    viewport.set(
      width / 2, 0, 0, width / 2,
      0, -height / 2, 0, height / 2,
      0, 0, 1, 0,
      0, 0, 0, 1,
    );
  }

  function drawInterior(p: number, pointer: number) {
    const entry = smooth(p, .37, .67);
    const walk = smooth(p, .665, .965);
    const detail = smooth(p, .93, .972);
    hall.hidden = floor.hidden = p < .35 || detail === 1;
    desk.hidden = detail === 0;
    if (p < .35) return;

    // Match the eyes at (867,434) in the hall to (1088,253) in the portrait.
    const w = width / cover, h = height / cover;
    const dx = clamp((mobile ? 0 : .155 * w) + pointer * 6, w / 2 - 584, 1088 - w / 2);
    const dy = clamp(-.18 * h, h / 2 - 688, 253 - h / 2);
    if (!hall.hidden) {
      const wide = 1 + .22 * entry;
      const zoom = wide * Math.pow(4.94 / wide, walk);
      const shiftX = MathUtils.lerp(31 + (mobile ? -31 : w * .075) * entry, dx, walk);
      const shiftY = MathUtils.lerp(-36.5 * wide, dy, walk);
      setCamera(-shiftX / zoom, shiftY / zoom, 900 / zoom - 900);
      render(hall, hallModel);
      render(floor, floorModel);
    }
    if (!desk.hidden) {
      setCamera(-dx, dy, 0);
      render(desk, deskModel);
      desk.style.opacity = String(detail);
    }
  }

  function draw(p: number, pointer: number) {
    if (!width || !height) return;
    drawInterior(p, pointer);
    // Match the 65px doorway in the plaza shot to the 508px close-up.
    const ratio = 508 / 65;
    const approach = Math.min(1, p / .34);
    const zoom = Math.pow(ratio, approach ** 1.35);
    const z = p < .34 ? 900 * ratio / zoom : 900 * (threshold - p) / (threshold - .34);
    const scale = 900 * cover / Math.max(z, 1);
    const visible = z > 5 && p > .30;
    const open = smooth(p, .35, .545);
    const align = smooth(p, .34, .50);
    const doorOffset = (doorY - H / 2) * (1 - align);
    const dx = pointer * 6 * smooth(p, .34, .4) * (1 - align);
    const dy = doorOffset + (mobile ? 0 : 3 * Math.sin(open * Math.PI));
    street.hidden = roof.hidden = p >= .35;
    if (!street.hidden) {
      const k = scale * ratio;
      const halfW = width / (2 * k), halfH = height / (2 * k);
      const aim = smooth(p, 0, .34);
      const cx = clamp(MathUtils.lerp(W / 2 + 10 * pointer, 839, aim), halfW, W - halfW);
      const cy = clamp(791 - MathUtils.lerp(320.5, doorOffset, aim) * cover / k, halfH, H - halfH);
      setCamera(cx - 839, 791 - cy, z / ratio);
      render(street, streetModel);
      roof.hidden = p > .125;
      if (!roof.hidden) render(roof, streetModel);
      street.style.opacity = String(1 - smooth(p, .302, .35));
    }

    facade.hidden = !visible;
    for (const leaf of leaves) leaf.element.hidden = !visible;
    if (!visible) return;
    setCamera(dx, dy, z);
    const angle = open * Math.PI * .565;
    for (const leaf of leaves) {
      turn.makeRotationY(-leaf.sign * angle);
      render(leaf.element, model.copy(leaf.hinge).multiply(turn).multiply(leaf.local));
    }
    render(facade, outside);
  }

  resize();
  return {
    resize, draw,
    dispose() {
      for (const { element } of leaves) element.remove();
      for (const element of [hall, floor, desk, facade, street, roof]) element.remove();
    },
  };
}
