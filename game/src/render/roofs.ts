import {
  Mesh,
  Scene,
  VertexData,
} from '@babylonjs/core';

/**
 * Gable-roof prism: ridge along X, eaves at y=0, ridge at y=1, width 1.
 * shared by the settlement's lots and the interior's roof view.
 */
export function createGableSource(scene: Scene, name: string): Mesh {
  const positions = new Float32Array([
    -0.5, 1, 0, // A ridge left
    0.5, 1, 0, // D ridge right
    -0.5, 0, 0.5, // B eave left front
    -0.5, 0, -0.5, // C eave left back
    0.5, 0, 0.5, // E eave right front
    0.5, 0, -0.5, // F eave right back
  ]);
  const A = 0;
  const D = 1;
  const B = 2;
  const C = 3;
  const E = 4;
  const F = 5;
  const indices = new Uint32Array([
    A, D, E, A, E, B, // front slope
    A, F, D, A, C, F, // back slope
    A, B, C, // left gable end
    D, F, E, // right gable end
    B, E, F, B, F, C, // underside (overhang)
  ]);
  const normals = new Float32Array(positions.length);
  VertexData.ComputeNormals(positions, indices, normals);
  const mesh = new Mesh(name, scene);
  const vd = new VertexData();
  vd.positions = positions;
  vd.indices = indices;
  vd.normals = normals;
  vd.applyToMesh(mesh);
  return mesh;
}
