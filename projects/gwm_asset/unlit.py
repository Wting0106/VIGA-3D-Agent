"""Use one identical linear color graph for feedback renders and emission baking."""
import bpy


def apply_unlit(objects):
    materials = set()
    for ob in objects:
        if not ob.data.materials:
            material = bpy.data.materials.new('Unlit default')
            ob.data.materials.append(material)
        for slot in ob.material_slots:
            if slot.material is None:
                slot.material = bpy.data.materials.new('Unlit default')
            materials.add(slot.material)
    for mat in materials:
        was_nodes = mat.use_nodes
        mat.use_nodes = True
        nt = mat.node_tree
        output = next((n for n in nt.nodes if n.type == 'OUTPUT_MATERIAL' and n.is_active_output), None)
        if output is None:
            output = nt.nodes.new('ShaderNodeOutputMaterial')
        surface = output.inputs['Surface']
        source = surface.links[0].from_node if surface.is_linked else None
        if source is not None and source.type not in {'BSDF_PRINCIPLED', 'EMISSION'}:
            raise ValueError('Unlit mode requires direct Principled or Emission material output: ' + mat.name)
        color = None if source is None else source.inputs.get('Base Color') or source.inputs.get('Color')
        if source is not None and source.type == 'EMISSION':
            emission = source
        else:
            emission = nt.nodes.new('ShaderNodeEmission')
            if color is not None and color.is_linked:
                nt.links.new(color.links[0].from_socket, emission.inputs['Color'])
            else:
                emission.inputs['Color'].default_value = color.default_value if was_nodes and color else mat.diffuse_color
            nt.links.new(emission.outputs[0], surface)
        # Absolute appearance, not an adjustable illumination/exposure parameter.
        for link in list(emission.inputs['Strength'].links):
            nt.links.remove(link)
        emission.inputs['Strength'].default_value = 1
        mat['gwm_appearance_mode'] = 'unlit'
    return sorted(mat.name for mat in materials)
