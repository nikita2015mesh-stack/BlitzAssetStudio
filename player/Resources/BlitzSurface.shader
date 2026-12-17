Shader "Blitz/Surface"
{
    Properties
    {
        _MainTex ("Base Color", 2D) = "white" {}
        _Tint ("Tint", Color) = (1,1,1,1)
    }
    SubShader
    {
        Tags { "RenderType"="Opaque" }
        Pass
        {
            CGPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #include "UnityCG.cginc"

            struct Input
            {
                float4 vertex : POSITION;
                float3 normal : NORMAL;
                float2 uv : TEXCOORD0;
            };
            struct Interpolated
            {
                float4 position : SV_POSITION;
                float3 normal : TEXCOORD0;
                float2 uv : TEXCOORD1;
            };
            sampler2D _MainTex;
            fixed4 _Tint;

            Interpolated vert(Input input)
            {
                Interpolated output;
                output.position = UnityObjectToClipPos(input.vertex);
                output.normal = UnityObjectToWorldNormal(input.normal);
                output.uv = input.uv;
                return output;
            }
            fixed4 frag(Interpolated input) : SV_Target
            {
                float3 direction = normalize(float3(-0.45, 0.90, -0.55));
                float light = 0.47 + 0.55 * saturate(dot(normalize(input.normal), direction));
                return fixed4(tex2D(_MainTex, input.uv).rgb * _Tint.rgb * light, 1);
            }
            ENDCG
        }
    }
}
